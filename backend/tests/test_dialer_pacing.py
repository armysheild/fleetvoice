from datetime import datetime, timedelta, timezone

from app.config import settings
from zoneinfo import ZoneInfo

import pytest

from app.redis_client import (acquire_call_slot, acquire_cps_token, next_caller_id,
                              release_call_slot)
from app.workers.scheduler import (apply_trai_window, compute_retry_at,
                                   compute_scheduled_at, is_audit_sample)

IST = ZoneInfo("Asia/Kolkata")


def ist(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=IST).astimezone(timezone.utc)


# ---------- TRAI window ----------

def test_trai_normal_arrival_within_window():
    # arrival 14:00 IST -> +45min = 14:45 IST, inside window: unchanged
    arrival = ist(2025, 6, 10, 14, 0)
    result = compute_scheduled_at(arrival)
    expected = (arrival + timedelta(minutes=45)).astimezone(IST)
    assert result.astimezone(IST).hour == expected.hour
    assert result.astimezone(IST).minute == expected.minute


def test_trai_early_morning_sleeper_arrival_deferred():
    # overnight sleeper arriving 05:30 IST -> +45min = 06:15 IST -> deferred to 09:15 same day
    arrival = ist(2025, 6, 10, 5, 30)
    result = compute_scheduled_at(arrival).astimezone(IST)
    assert result.hour == 9 and result.minute == 15
    assert result.day == 10


def test_trai_late_night_arrival_deferred_to_next_morning():
    # arrival 21:30 IST -> +45min = 22:15 IST -> outside window -> 09:15 NEXT day
    arrival = ist(2025, 6, 10, 21, 30)
    result = compute_scheduled_at(arrival).astimezone(IST)
    assert result.hour == 9 and result.minute == 15
    assert result.day == 11


def test_trai_evening_edge_inside_window():
    # arrival 20:00 IST -> 20:45 still inside window (before 21:00)
    arrival = ist(2025, 6, 10, 20, 0)
    result = compute_scheduled_at(arrival).astimezone(IST)
    assert result.hour == 20 and result.minute == 45


def test_retry_respects_window():
    # retry computed at 22:00 IST -> pushed to next 09:15
    now = ist(2025, 6, 10, 22, 0)
    retry = compute_retry_at(now).astimezone(IST)
    assert retry.hour == 9 and retry.minute == 15 and retry.day == 11


def test_audit_sample_deterministic_and_roughly_10pct():
    assert is_audit_sample("op1", "+919999999999") == is_audit_sample("op1", "+919999999999")
    hits = sum(is_audit_sample("op1", f"+9198000{i:05d}") for i in range(1000))
    assert 40 < hits < 170  # statistical sanity around 10%


# ---------- Redis rate limiting ----------

async def test_cps_limiter_enforces_per_second_cap():
    op = "op-cps"
    results = [await acquire_cps_token(op, 3) for _ in range(5)]
    assert results[:3] == [True, True, True]
    assert results[3:] == [False, False]


async def test_cps_limiter_window_expires():
    import time
    op = "op-cps-expire"
    assert await acquire_cps_token(op, 1) is True
    assert await acquire_cps_token(op, 1) is False
    # artificially age entries by rewriting scores (simulate 2 seconds passing)
    from app.redis_client import get_redis
    r = get_redis()
    key = f"cps:{op}"
    members = await r.zrange(key, 0, -1, withscores=True)
    for member, score in members:
        await r.zadd(key, {member: score - 2000})
    assert await acquire_cps_token(op, 1) is True


async def test_concurrency_semaphore():
    op = "op-sem"
    assert await acquire_call_slot(op, 2, "job-1") is True
    assert await acquire_call_slot(op, 2, "job-2") is True
    assert await acquire_call_slot(op, 2, "job-3") is False  # at capacity
    assert await acquire_call_slot(op, 2, "job-1") is True  # same job is idempotent
    await release_call_slot(op, "job-1")
    assert await acquire_call_slot(op, 2, "job-3") is True


async def test_caller_id_round_robin():
    pool = ["+911", "+912", "+913"]
    picks = [await next_caller_id("op-rr", pool) for _ in range(7)]
    assert picks == ["+911", "+912", "+913", "+911", "+912", "+913", "+911"]


# ---------- Dialer end-to-end pacing ----------

async def test_dialer_respects_cps_and_concurrency():
    """Seed 6 due jobs for an operator with max_cps=2; exactly 2 get dialed per pass,
    caller IDs rotate, and the Plivo API receives correct payload."""
    from app.database import SessionLocal
    from app.models import Bus, CallJob, CallStatus, Operator, RoutingMode, Trip
    from app.workers.dialer import dial_due_jobs

    placed_payloads = []

    class MockResponse:
        content = b'{"call_uuid":"uuid-x"}'
        def raise_for_status(self): pass
        def json(self): return {"call_uuid": "uuid-x"}

    class MockHTTP:
        async def post(self, url, json):
            placed_payloads.append((url, json))
            return MockResponse()

    async with SessionLocal() as db:
        op = Operator(name="Test Op", slug="test-op", routing_mode=RoutingMode.ALL_VOICE,
                      caller_id_pool=["+91111", "+91222"], max_cps=2, max_concurrency=50)
        db.add(op)
        await db.flush()
        bus = Bus(operator_id=op.id, bus_number="MH-20-BL-0001", default_route="A to B")
        db.add(bus)
        await db.flush()
        now = datetime.now(timezone.utc)
        trip = Trip(operator_id=op.id, bus_id=bus.id, route_name="A to B", driver_name="D",
                    scheduled_arrival=now, actual_arrival=now, delay_minutes=0)
        db.add(trip)
        await db.flush()
        for i in range(6):
            db.add(CallJob(operator_id=op.id, trip_id=trip.id, passenger_name=f"P{i}",
                           passenger_phone=f"+91900000000{i}", scheduled_at=now - timedelta(minutes=1),
                           status=CallStatus.QUEUED))
        await db.commit()

    dialed = await dial_due_jobs(http_client=MockHTTP())
    assert dialed == 2  # capped by max_cps=2

    # caller IDs rotated across the pool
    from_ids = [p[1]["from"] for p in placed_payloads]
    assert from_ids == ["+91111", "+91222"]

    # correct plivo payload shape
    _, payload = placed_payloads[0]
    assert payload["time_limit"] == settings.call_time_limit_seconds
    assert "answer_url" in payload and "call_job_id=" in payload["answer_url"]
    assert "hangup_url" in payload

    # jobs moved to DIALING with recorded uuid
    async with SessionLocal() as db:
        from sqlalchemy import select
        jobs = (await db.execute(select(CallJob).where(CallJob.status == CallStatus.DIALING))).scalars().all()
        assert len(jobs) == 2
        assert all(j.plivo_call_uuid == "uuid-x" for j in jobs)
        assert all(j.attempt_count == 1 for j in jobs)
        queued = (await db.execute(select(CallJob).where(CallJob.status == CallStatus.QUEUED))).scalars().all()
        assert len(queued) == 4  # the rest wait for the next pass
