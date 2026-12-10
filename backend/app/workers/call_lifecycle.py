"""Shared terminal-state handling for Plivo hangup callbacks and stale-call sweeps."""
import logging
from datetime import datetime, timezone

from ..config import settings
from ..models import CallJob, CallStatus
from ..redis_client import release_call_slot, release_quota_reservation
from .scheduler import compute_retry_at

log = logging.getLogger(__name__)

NO_ANSWER_CAUSES = {
    "NO_ANSWER", "NO ANSWER", "NO-ANSWER", "BUSY", "USER_BUSY", "USER BUSY",
    "NO USER RESPONSE", "CALL_REJECTED", "CALL REJECTED", "REJECTED",
}
FAILED_CAUSES = {"FAILED", "TIMEOUT", "CANCEL", "CANCELLED", "CANCELED", "ORIGINATOR_CANCEL"}
ACTIVE_STATUSES = {CallStatus.DIALING, CallStatus.IN_PROGRESS}


def normalize_cause(value: str | None) -> str:
    return (value or "").strip().upper().replace("_", " ")


def parse_int(value, default: int = 0) -> int:
    try:
        return int(value or default)
    except (TypeError, ValueError):
        return default


async def release_call_resources(job: CallJob):
    """Idempotently release Redis capacity and minimum-minute reservations."""
    await release_call_slot(job.operator_id, job.id)
    await release_quota_reservation(job.operator_id, job.id)


def apply_call_outcome(job: CallJob, *, duration_seconds: int | None = None,
                       billed_duration_seconds: int | None = None,
                       hangup_cause: str = "", now: datetime | None = None) -> bool:
    """Apply a terminal telephony outcome to an active job.

    Returns True when a state transition was applied. Retries are represented by
    putting the job back into QUEUED with a fresh scheduled_at; terminal outcomes
    use COMPLETED/NO_ANSWER/SHORT_DROP/FAILED. The function is deliberately
    idempotent: duplicate callbacks for an already terminal/requeued job do not
    overwrite the first outcome.
    """
    if job.status not in ACTIVE_STATUSES:
        return False

    now = now or datetime.now(timezone.utc)
    duration = max(0, duration_seconds or 0)
    if duration and job.media_stream_connected:
        # Plivo's Duration is answer duration even when the media stream failed.
        # Only the stream-equipped leg counts as a feedback conversation.
        job.connected_seconds = max(job.connected_seconds, duration)
    if billed_duration_seconds:
        job.billed_seconds = max(job.billed_seconds, billed_duration_seconds)
    elif job.connected_seconds and not job.billed_seconds:
        # FleetVoice's plan accounting uses a one-minute minimum per connected call.
        job.billed_seconds = max(job.connected_seconds, 60)

    connected = job.connected_seconds
    normalized = normalize_cause(hangup_cause)
    no_answer = normalized in {c.replace("_", " ") for c in NO_ANSWER_CAUSES}
    failed = normalized in {c.replace("_", " ") for c in FAILED_CAUSES}
    too_short = connected < settings.min_connected_seconds_for_review

    if no_answer or failed or too_short:
        if job.attempt_count < settings.max_attempts:
            job.status = CallStatus.QUEUED
            job.scheduled_at = compute_retry_at(now)
            log.info("rescheduling job %s for retry at %s", job.id, job.scheduled_at)
        else:
            if no_answer:
                job.status = CallStatus.NO_ANSWER
            elif too_short and not failed:
                job.status = CallStatus.SHORT_DROP
            else:
                job.status = CallStatus.FAILED
    else:
        job.status = CallStatus.COMPLETED

    job.updated_at = now
    return True


async def sweep_stale_active_jobs(db, *, older_than: datetime, limit: int = 50) -> int:
    """Finalize active jobs whose Plivo callback was lost.

    Without this safety net a callback outage would strand capacity and leave jobs
    permanently IN_PROGRESS/DIALING. Since the real outcome is unknown, they are
    retried while attempts remain and then marked FAILED.
    """
    from sqlalchemy import select
    rows = (await db.execute(select(CallJob).where(
        CallJob.status.in_(list(ACTIVE_STATUSES)),
        CallJob.updated_at < older_than,
    ).limit(limit))).scalars().all()
    changed = 0
    for job in rows:
        if apply_call_outcome(job, hangup_cause="FAILED", now=datetime.now(timezone.utc)):
            changed += 1
    if changed:
        await db.commit()
        for job in rows:
            await release_call_resources(job)
    return changed
