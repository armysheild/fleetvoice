"""Redis rate-limited outbound dialer.

Polls for due QUEUED jobs, atomically claims them, reserves the minimum billable
minute, enforces per-operator CPS/concurrency, rotates caller IDs round-robin,
and places calls through the Plivo REST API with a hard per-call time limit.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select, update

from ..config import settings
from ..database import SessionLocal
from ..models import (MINIMUM_BILLABLE_SECONDS_PER_ANSWERED_CALL, CallJob,
                      CallStatus, Operator)
from ..redis_client import (acquire_call_slot, acquire_cps_token, acquire_quota_reservation,
                            next_caller_id, release_call_slot, release_quota_reservation)
from .call_lifecycle import release_call_resources, sweep_stale_active_jobs
from .scheduler import apply_trai_window

log = logging.getLogger(__name__)


async def place_plivo_call(job: CallJob, operator: Operator, caller_id: str,
                           http_client: httpx.AsyncClient | None = None) -> dict:
    """Place a single outbound call via Plivo. Returns the API response JSON."""
    url = f"{settings.plivo_api_base}/Account/{settings.plivo_auth_id}/Call/"
    payload = {
        "from": caller_id,
        "to": job.passenger_phone,
        "answer_url": f"{settings.public_base_url.rstrip('/')}/api/v1/webhooks/plivo/answer?call_job_id={job.id}",
        "answer_method": "POST",
        "hangup_url": f"{settings.public_base_url.rstrip('/')}/api/v1/webhooks/plivo/hangup?call_job_id={job.id}",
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


async def billed_seconds_total(db, operator: Operator) -> int:
    """Lifetime billed seconds consumed against prepaid minute credit."""
    return (await db.execute(select(func.coalesce(func.sum(CallJob.billed_seconds), 0)).where(
        CallJob.operator_id == operator.id,
    ))).scalar() or 0


async def minute_balance_seconds(db, operator: Operator) -> int:
    """Unbilled prepaid seconds remaining for this operator."""
    billed = await billed_seconds_total(db, operator)
    return max(0, operator.minute_credit_seconds - billed)


async def quota_exhausted(db, operator: Operator) -> bool:
    """True when there is not enough prepaid credit for the minimum answer pulse."""
    return await minute_balance_seconds(db, operator) < MINIMUM_BILLABLE_SECONDS_PER_ANSWERED_CALL


async def reserve_call_quota(db, operator: Operator, job: CallJob) -> bool:
    """Atomically reserve the maximum billable time before starting a call.

    Reservations are released after settlement, so they do not consume credit; they
    only prevent many simultaneous calls from overshooting the remaining balance.
    """
    remaining_seconds = await minute_balance_seconds(db, operator)
    max_reservations = remaining_seconds // settings.quota_reservation_seconds
    return await acquire_quota_reservation(
        operator.id, job.id, int(max_reservations), ttl_seconds=settings.active_call_timeout_seconds
    )


async def promote_expired_whatsapp_jobs(db, now: datetime) -> int:
    """Fall back to voice when a WhatsApp feedback request receives no reply."""
    cutoff = now - timedelta(minutes=settings.whatsapp_response_timeout_minutes)
    rows = (await db.execute(select(CallJob).where(
        CallJob.status == CallStatus.WHATSAPP_SENT,
        CallJob.updated_at < cutoff,
    ).limit(100))).scalars().all()
    for job in rows:
        job.status = CallStatus.QUEUED
        job.scheduled_at = now
        job.updated_at = now
    if rows:
        await db.commit()
    return len(rows)


def api_failure_retry_at(attempt_count: int) -> datetime:
    """Backoff vendor/API failures without confusing them with no-answer retries."""
    delay_minutes = min(5 * max(1, attempt_count), 30)
    return apply_trai_window(datetime.now(timezone.utc) + timedelta(minutes=delay_minutes))


async def _release_resources(operator_id: str, job_id: str):
    await release_call_slot(operator_id, job_id)
    await release_quota_reservation(operator_id, job_id)


async def dial_due_jobs(limit: int = 20, http_client: httpx.AsyncClient | None = None) -> int:
    """One dialer pass: pick due QUEUED jobs and attempt to dial them.

    Returns the number of calls successfully placed. Exposed as a function
    (not just a loop) so tests can drive it deterministically.
    """
    now = datetime.now(timezone.utc)
    dialed = 0
    async with SessionLocal() as db:
        await promote_expired_whatsapp_jobs(db, now)
        rows = (await db.execute(
            select(CallJob).where(
                CallJob.status == CallStatus.QUEUED,
                CallJob.scheduled_at <= now,
            ).order_by(CallJob.scheduled_at).limit(limit)
        )).scalars().all()

        blocked_operators = set()
        for job in rows:
            if job.operator_id in blocked_operators:
                continue
            operator = await db.get(Operator, job.operator_id)
            if not operator:
                job.status = CallStatus.FAILED
                await db.commit()
                continue

            if await quota_exhausted(db, operator):
                # prepaid minute balance exhausted — leave jobs queued until a top-up
                continue

            if not (operator.caller_id_pool or []):
                # Configuration errors must fail visibly instead of hot-looping Plivo.
                job.status = CallStatus.FAILED
                job.updated_at = datetime.now(timezone.utc)
                await db.commit()
                log.error("job %s failed: operator %s has no caller IDs", job.id, operator.id)
                continue

            # Claim the database row before touching Redis capacity. This ordering
            # prevents two dialer workers from both acquiring/releasing the same
            # job-keyed slot when they race on the same QUEUED row.
            claim_time = datetime.now(timezone.utc)
            claim = await db.execute(
                update(CallJob).where(
                    CallJob.id == job.id,
                    CallJob.status == CallStatus.QUEUED,
                ).values(
                    status=CallStatus.DIALING,
                    media_stream_connected=False,
                    updated_at=claim_time,
                )
            )
            await db.commit()
            if claim.rowcount != 1:
                continue  # another worker claimed it first
            await db.refresh(job)

            async def unstart_claim():
                job.status = CallStatus.QUEUED
                job.updated_at = datetime.now(timezone.utc)
                await db.commit()

            if not await acquire_call_slot(
                operator.id, operator.max_concurrency, job.id,
                stale_after_seconds=settings.active_call_timeout_seconds,
            ):
                await unstart_claim()
                blocked_operators.add(operator.id)
                continue  # this operator is at capacity; other tenants can still dial

            if not await reserve_call_quota(db, operator, job):
                await release_call_slot(operator.id, job.id)
                await unstart_claim()
                continue  # leave queued for upgrade/next billing cycle

            if not await acquire_cps_token(operator.id, operator.max_cps):
                await _release_resources(operator.id, job.id)
                await unstart_claim()
                blocked_operators.add(operator.id)
                continue  # this operator's CPS is saturated; other tenants can still dial

            caller_id = await next_caller_id(operator.id, operator.caller_id_pool or [])
            job.caller_id_used = caller_id
            job.attempt_count += 1
            job.attempt_billed_seconds = 0
            job.updated_at = datetime.now(timezone.utc)
            await db.commit()

            try:
                result = await place_plivo_call(job, operator, caller_id, http_client)
                job.plivo_call_uuid = (result.get("call_uuid")
                                       or (result.get("call_uuids") or [None])[0]
                                       or result.get("request_uuid"))
                job.updated_at = datetime.now(timezone.utc)
                await db.commit()
                dialed += 1
                log.info("dialed job %s -> %s (uuid %s)", job.id, job.passenger_phone, job.plivo_call_uuid)
            except Exception as e:
                log.error("dial failed for job %s: %s", job.id, e)
                if job.attempt_count < settings.max_attempts:
                    job.status = CallStatus.QUEUED
                    job.scheduled_at = api_failure_retry_at(job.attempt_count)
                else:
                    job.status = CallStatus.FAILED
                job.updated_at = datetime.now(timezone.utc)
                await db.commit()
                await release_call_resources(job)

    return dialed


async def dialer_loop(poll_seconds: float = 2.0, stop_event: asyncio.Event | None = None):
    log.info("dialer loop started")
    while stop_event is None or not stop_event.is_set():
        try:
            cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.active_call_timeout_seconds)
            async with SessionLocal() as db:
                await sweep_stale_active_jobs(db, older_than=cutoff)
            await dial_due_jobs()
        except Exception as e:
            log.error("dialer pass failed: %s", e)
        await asyncio.sleep(poll_seconds)
