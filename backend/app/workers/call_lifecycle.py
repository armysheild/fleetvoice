"""Shared terminal-state handling for Plivo hangup callbacks and stale-call sweeps."""
import logging
from datetime import datetime, timezone

from ..config import settings
from ..models import (MINIMUM_BILLABLE_SECONDS_PER_ANSWERED_CALL,
                      CallJob, CallStatus)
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


def round_up_billing_pulse(seconds: int) -> int:
    """India voice billing uses 30/30 pulses: 1s -> 30s, 61s -> 90s."""
    if seconds <= 0:
        return 0
    pulse = MINIMUM_BILLABLE_SECONDS_PER_ANSWERED_CALL
    return ((seconds + pulse - 1) // pulse) * pulse


def record_billed_usage(job: CallJob, *, duration_seconds: int = 0,
                        billed_duration_seconds: int = 0,
                        call_uuid: str | None = None) -> int:
    """Add carrier-billed seconds across retry attempts without double counting.

    Plivo sends a unique call UUID for each physical outbound attempt. We retain
    the highest reported BillDuration per UUID because the stream finalizer can
    estimate usage before the authoritative hangup callback arrives. Returns the
    newly added seconds.
    """
    amount = max(0, billed_duration_seconds or 0)
    if not amount and duration_seconds > 0:
        amount = round_up_billing_pulse(duration_seconds)
    if amount <= 0:
        return 0

    if call_uuid:
        amounts = dict(job.billed_call_amounts or {})
        previous = int(amounts.get(call_uuid) or 0)
        if amount <= previous:
            return 0
        amounts[call_uuid] = amount
        job.billed_call_amounts = amounts
        delta = amount - previous
        job.billed_seconds += delta
        if call_uuid == job.plivo_call_uuid:
            job.attempt_billed_seconds = max(job.attempt_billed_seconds, amount)
        return delta

    # Development/test callbacks may omit CallUUID. Within one attempt, treat a
    # larger value as a correction; a new dial attempt resets attempt_billed_seconds.
    previous = job.attempt_billed_seconds
    if amount <= previous:
        return 0
    delta = amount - previous
    job.attempt_billed_seconds = amount
    job.billed_seconds += delta
    return delta


def parse_int(value, default: int = 0) -> int:
    try:
        return int(value or default)
    except (TypeError, ValueError):
        return default


async def release_call_resources(job: CallJob):
    """Idempotently release Redis capacity and prepaid-call reservations."""
    await release_call_slot(job.operator_id, job.id)
    await release_quota_reservation(job.operator_id, job.id)


def apply_call_outcome(job: CallJob, *, duration_seconds: int | None = None,
                       billed_duration_seconds: int | None = None,
                       hangup_cause: str = "", now: datetime | None = None,
                       call_uuid: str | None = None) -> bool:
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
    record_billed_usage(
        job,
        duration_seconds=duration,
        billed_duration_seconds=billed_duration_seconds or 0,
        call_uuid=call_uuid,
    )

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
