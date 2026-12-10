"""Redis rate-limited outbound dialer.

Polls for due QUEUED jobs, enforces per-operator CPS (sliding window) and
concurrency (semaphore), rotates caller IDs round-robin, and places calls
through the Plivo REST API with a hard per-call time limit.
"""
import asyncio
import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy import select

from ..config import settings
from ..database import SessionLocal
from ..models import CallJob, CallStatus, Operator
from ..redis_client import acquire_call_slot, acquire_cps_token, next_caller_id, release_call_slot

log = logging.getLogger(__name__)


async def place_plivo_call(job: CallJob, operator: Operator, caller_id: str,
                           http_client: httpx.AsyncClient | None = None) -> dict:
    """Place a single outbound call via Plivo. Returns the API response JSON."""
    url = f"{settings.plivo_api_base}/Account/{settings.plivo_auth_id}/Call/"
    payload = {
        "from": caller_id,
        "to": job.passenger_phone,
        "answer_url": f"{settings.public_base_url}/api/v1/webhooks/plivo/answer?call_job_id={job.id}",
        "answer_method": "POST",
        "hangup_url": f"{settings.public_base_url}/api/v1/webhooks/plivo/hangup?call_job_id={job.id}",
        "hangup_method": "POST",
        "time_limit": settings.call_time_limit_seconds,
    }
    own_client = http_client is None
    client = http_client or httpx.AsyncClient(
        auth=(settings.plivo_auth_id, settings.plivo_auth_token), timeout=15
    )
    try:
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        return resp.json() if resp.content else {}
    finally:
        if own_client:
            await client.aclose()


async def dial_due_jobs(limit: int = 20, http_client: httpx.AsyncClient | None = None) -> int:
    """One dialer pass: pick due QUEUED jobs and attempt to dial them.

    Returns the number of calls successfully placed. Exposed as a function
    (not just a loop) so tests can drive it deterministically.
    """
    now = datetime.now(timezone.utc)
    dialed = 0
    async with SessionLocal() as db:
        rows = (await db.execute(
            select(CallJob).where(
                CallJob.status == CallStatus.QUEUED,
                CallJob.scheduled_at <= now,
            ).order_by(CallJob.scheduled_at).limit(limit)
        )).scalars().all()

        for job in rows:
            operator = await db.get(Operator, job.operator_id)
            if not operator:
                job.status = CallStatus.FAILED
                continue

            if await quota_exhausted(db, operator):
                # plan minutes exhausted — leave jobs queued; they drain when the
                # tenant upgrades or the next billing cycle begins
                continue

            if not await acquire_call_slot(operator.id, operator.max_concurrency):
                break  # operator at capacity; try again next pass

            if not await acquire_cps_token(operator.id, operator.max_cps):
                await release_call_slot(operator.id)
                break  # CPS saturated; remaining jobs wait for the next pass

            caller_id = await next_caller_id(operator.id, operator.caller_id_pool or [])
            job.status = CallStatus.DIALING
            job.attempt_count += 1
            job.caller_id_used = caller_id
            await db.commit()

            try:
                result = await place_plivo_call(job, operator, caller_id, http_client)
                job.plivo_call_uuid = (result.get("call_uuid")
                                       or (result.get("call_uuids") or [None])[0]
                                       or result.get("request_uuid"))
                await db.commit()
                dialed += 1
                log.info("dialed job %s -> %s (uuid %s)", job.id, job.passenger_phone, job.plivo_call_uuid)
            except Exception as e:
                log.error("dial failed for job %s: %s", job.id, e)
                job.status = CallStatus.QUEUED  # retry on a later pass
                job.attempt_count -= 1
                await db.commit()
                await release_call_slot(operator.id)

    return dialed


async def quota_exhausted(db, operator: Operator) -> bool:
    """True when the tenant has burned their plan minutes for the current billing cycle."""
    from sqlalchemy import func, select
    now = datetime.now(timezone.utc)
    cycle_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    billed = (await db.execute(select(func.coalesce(func.sum(CallJob.billed_seconds), 0)).where(
        CallJob.operator_id == operator.id, CallJob.created_at >= cycle_start,
    ))).scalar() or 0
    return (billed / 60.0) >= operator.monthly_minute_quota


async def dialer_loop(poll_seconds: float = 2.0, stop_event: asyncio.Event | None = None):
    log.info("dialer loop started")
    while stop_event is None or not stop_event.is_set():
        try:
            await dial_due_jobs()
        except Exception as e:
            log.error("dialer pass failed: %s", e)
        await asyncio.sleep(poll_seconds)
