"""Scheduling logic: post-arrival delay, TRAI commercial window, retries."""
import hashlib
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ..config import settings

IST = ZoneInfo("Asia/Kolkata")


def _as_ist(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST)


def apply_trai_window(dt: datetime) -> datetime:
    """Enforce TRAI commercial calling hours 09:00-21:00 IST.

    If the proposed time falls outside the window:
    - before 09:00  -> defer to 09:15 same morning
    - at/after 21:00 -> defer to 09:15 next morning
    """
    ist = _as_ist(dt)
    start = settings.trai_window_start_hour
    end = settings.trai_window_end_hour
    if start <= ist.hour < end:
        return dt
    if ist.hour < start:
        deferred = ist.replace(hour=start, minute=15, second=0, microsecond=0)
    else:
        deferred = (ist + timedelta(days=1)).replace(hour=start, minute=15, second=0, microsecond=0)
    return deferred.astimezone(timezone.utc)


def compute_scheduled_at(actual_arrival: datetime) -> datetime:
    """45 minutes after actual arrival, clamped to the TRAI window."""
    if actual_arrival.tzinfo is None:
        actual_arrival = actual_arrival.replace(tzinfo=timezone.utc)
    proposed = actual_arrival + timedelta(minutes=settings.post_arrival_delay_minutes)
    return apply_trai_window(proposed)


def compute_retry_at(now: datetime | None = None) -> datetime:
    """Retry after the configured delay, clamped to the TRAI window."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return apply_trai_window(now + timedelta(hours=settings.retry_delay_hours))


def is_audit_sample(operator_id: str, passenger_phone: str) -> bool:
    """Deterministic 10% audit sample keyed on operator+phone."""
    digest = hashlib.sha256(f"{operator_id}:{passenger_phone}".encode()).hexdigest()
    return int(digest[:8], 16) % 100 < 10
