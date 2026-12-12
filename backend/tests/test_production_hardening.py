"""Regression tests for production-hardening defects found in review."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.models import Bus, CallJob, CallReview, CallStatus, Operator, RoutingMode, Trip
from app.storage import presigned_url, put_recording


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def signup(c, email="hardening@fleet.in"):
    resp = await c.post("/api/v1/auth/signup", json={
        "operator_name": "Hardening Fleet", "full_name": "Owner",
        "email": email, "password": "password123",
    })
    assert resp.status_code == 200, resp.text
    return resp.json()


def aware(dt):
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def auth(token):
    return {"Authorization": f"Bearer {token}"}


async def seed_job(status=CallStatus.IN_PROGRESS, **overrides):
    async with SessionLocal() as db:
        op = Operator(name="Ops", slug=f"ops-{datetime.now().timestamp()}",
                      routing_mode=RoutingMode.ALL_VOICE, caller_id_pool=["+919111111111"],
                      max_cps=3, max_concurrency=5)
        db.add(op)
        await db.flush()
        bus = Bus(operator_id=op.id, bus_number="MH-01-AA-0001")
        db.add(bus)
        await db.flush()
        now = datetime.now(timezone.utc)
        trip = Trip(operator_id=op.id, bus_id=bus.id, route_name="A to B", driver_name="Driver",
                    scheduled_arrival=now, actual_arrival=now)
        db.add(trip)
        await db.flush()
        values = dict(operator_id=op.id, trip_id=trip.id, passenger_name="Passenger",
                      passenger_phone="+919812345678", scheduled_at=now, status=status,
                      attempt_count=1, media_stream_connected=True)
        values.update(overrides)
        job = CallJob(**values)
        db.add(job)
        await db.commit()
        return job.id, op.id


async def test_signed_local_media_url_required(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "local_storage_dir", str(tmp_path))
    key = "recordings/op/job.wav"
    put_recording(key, b"wavbytes")
    signed = presigned_url(key)
    parsed = urlparse(signed)
    query = parse_qs(parsed.query)

    async with client() as c:
        unsigned = await c.get(f"/media/{key}")
        assert unsigned.status_code == 403
        bad = await c.get(f"/media/{key}?expires={query['expires'][0]}&signature=bad")
        assert bad.status_code == 403
        good = await c.get(f"{parsed.path}?{parsed.query}")
        assert good.status_code == 200
        assert good.content == b"wavbytes"


async def test_manifest_deduplicates_same_payload_and_reupload():
    async with client() as c:
        data = await signup(c, "dupe@fleet.in")
        token = data["token"]
        now = datetime.now(timezone.utc).isoformat()
        payload = {
            "bus_number": "MH-01-AA-0001", "route_name": "A to B", "driver_name": "D",
            "external_trip_code": "T1", "scheduled_arrival": now, "actual_arrival": now,
            "passengers": [
                {"passenger_name": "P1", "passenger_phone": "9876543210"},
                {"passenger_name": "P1 duplicate", "passenger_phone": "+91 98765 43210"},
            ],
        }
        first = await c.post("/api/v1/manifests/ingest", json=payload, headers=auth(token))
        assert first.status_code == 200, first.text
        assert first.json()["jobs_created"] == 1
        second = await c.post("/api/v1/manifests/ingest", json=payload, headers=auth(token))
        assert second.status_code == 200, second.text
        assert second.json()["jobs_created"] == 0


async def test_csv_naive_timestamps_are_india_local():
    from zoneinfo import ZoneInfo
    from app.api.manifests import _parse_dt
    parsed = _parse_dt("2025-06-10 14:00:00")
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == ZoneInfo("Asia/Kolkata").utcoffset(parsed.replace(tzinfo=None))


async def test_csv_datetime_formats_and_date_only_rejection():
    from fastapi import HTTPException
    from app.api.manifests import _parse_dt

    indian = _parse_dt("10/06/2025 02:30 PM")
    assert (indian.hour, indian.minute, indian.utcoffset()) == (14, 30, timedelta(hours=5, minutes=30))
    zoned = _parse_dt("2025-06-10T14:00:00+05:30")
    assert zoned.astimezone(timezone.utc) == datetime(2025, 6, 10, 8, 30, tzinfo=timezone.utc)
    fractional = _parse_dt("2025-06-10T14:00:00.250Z")
    assert fractional.microsecond == 250000

    for raw in ("2025-06-10", "32/06/2025 14:00", "10 June 2025 2pm"):
        try:
            _parse_dt(raw)
            raise AssertionError(f"date-only/invalid timestamp accepted: {raw}")
        except HTTPException as exc:
            assert exc.status_code == 422


async def test_csv_incomplete_passenger_row_is_rejected_not_skipped():
    async with client() as c:
        data = await signup(c, "csvblank@fleet.in")
        token = data["token"]
        csv_body = (
            "bus_number,route_name,driver_name,scheduled_arrival,actual_arrival,passenger_name,passenger_phone\n"
            "MH-01-AA-0001,A to B,Driver,2025-06-10 14:00:00,2025-06-10 14:10:00,Valid Passenger,9876543210\n"
            "MH-01-AA-0001,A to B,Driver,2025-06-10 14:00:00,2025-06-10 14:10:00,Missing Phone,\n"
        )
        resp = await c.post("/api/v1/manifests/upload-csv",
                            files={"file": ("manifest.csv", csv_body, "text/csv")}, headers=auth(token))
        assert resp.status_code == 422, resp.text
        assert "row 3 missing values" in resp.json()["detail"]
    async with SessionLocal() as db:
        jobs = (await db.execute(select(CallJob))).scalars().all()
        assert jobs == []


async def test_csv_conflicting_repeated_trip_datetime_is_rejected():
    async with client() as c:
        data = await signup(c, "csvconflict@fleet.in")
        token = data["token"]
        csv_body = (
            "bus_number,route_name,driver_name,external_trip_code,scheduled_arrival,actual_arrival,passenger_name,passenger_phone\n"
            "MH-01-AA-0001,A to B,Driver,T1,2025-06-10 14:00:00,2025-06-10 14:10:00,P1,9876543210\n"
            "MH-01-AA-0001,A to B,Driver,T1,2025-06-10 14:00:00,2025-06-10 14:20:00,P2,9876543211\n"
        )
        resp = await c.post("/api/v1/manifests/upload-csv",
                            files={"file": ("manifest.csv", csv_body, "text/csv")}, headers=auth(token))
        assert resp.status_code == 422, resp.text
        assert "actual_arrival" in resp.json()["detail"]


async def test_csv_blank_language_defaults_to_auto_and_explicit_value_is_override():
    async with client() as c:
        data = await signup(c, "csvlang@fleet.in")
        token = data["token"]
        csv_body = (
            "bus_number,route_name,driver_name,external_trip_code,scheduled_arrival,actual_arrival,passenger_name,passenger_phone,preferred_language\n"
            "MH-01-AA-0001,A to B,Driver,T1,2025-06-10 14:00:00,2025-06-10 14:10:00,Auto Passenger,9876543210,\n"
            "MH-01-AA-0001,A to B,Driver,T1,2025-06-10 14:00:00,2025-06-10 14:10:00,Marathi Passenger,9876543211,mr-IN\n"
        )
        resp = await c.post("/api/v1/manifests/upload-csv",
                            files={"file": ("manifest.csv", csv_body, "text/csv")}, headers=auth(token))
        assert resp.status_code == 200, resp.text
    async with SessionLocal() as db:
        jobs = (await db.execute(select(CallJob).where(CallJob.passenger_phone.in_(["+919876543210", "+919876543211"])))).scalars().all()
        by_phone = {job.passenger_phone: job.preferred_language for job in jobs}
        assert by_phone == {"+919876543210": "auto", "+919876543211": "mr-IN"}


async def test_short_connected_hangup_retries_instead_of_terminal_short_drop():
    job_id, _ = await seed_job(connected_seconds=3)
    async with client() as c:
        resp = await c.post(f"/api/v1/webhooks/plivo/hangup?call_job_id={job_id}", data={
            "Duration": "3", "BillDuration": "0", "HangupCause": "NORMAL_CLEARING",
        })
        assert resp.status_code == 200, resp.text
    async with SessionLocal() as db:
        job = await db.get(CallJob, job_id)
        assert job.status == CallStatus.QUEUED
        assert aware(job.scheduled_at) > datetime.now(timezone.utc) + timedelta(minutes=30)


async def test_completed_hangup_is_terminal_and_idempotent():
    job_id, _ = await seed_job(connected_seconds=12)
    async with client() as c:
        for _ in range(2):
            resp = await c.post(f"/api/v1/webhooks/plivo/hangup?call_job_id={job_id}", data={
                "Duration": "12", "BillDuration": "60", "HangupCause": "NORMAL_CLEARING",
            })
            assert resp.status_code == 200, resp.text
    async with SessionLocal() as db:
        job = await db.get(CallJob, job_id)
        assert job.status == CallStatus.COMPLETED
        assert job.billed_seconds == 60


async def test_dialer_vendor_failure_backs_off_and_preserves_attempt():
    from app.workers.dialer import dial_due_jobs
    job_id, op_id = await seed_job(status=CallStatus.QUEUED, attempt_count=0,
                                   scheduled_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    calls = []

    class FailingHTTP:
        async def post(self, url, json):
            calls.append((url, json))
            raise RuntimeError("vendor outage")

    assert await dial_due_jobs(http_client=FailingHTTP()) == 0
    assert len(calls) == 1
    async with SessionLocal() as db:
        job = await db.get(CallJob, job_id)
        assert job.status == CallStatus.QUEUED
        assert job.attempt_count == 1
        assert aware(job.scheduled_at) > datetime.now(timezone.utc) + timedelta(minutes=2)

    assert await dial_due_jobs(http_client=FailingHTTP()) == 0
    assert len(calls) == 1  # no immediate hot-loop retry


async def test_operator_settings_validation_is_422_not_500():
    async with client() as c:
        data = await signup(c, "settings@fleet.in")
        token = data["token"]
        bad_mode = await c.patch("/api/v1/operators/me", json={"routing_mode": "BROKEN"}, headers=auth(token))
        assert bad_mode.status_code == 422
        bad_cps = await c.patch("/api/v1/operators/me", json={"max_cps": 0}, headers=auth(token))
        assert bad_cps.status_code == 422


async def test_billing_webhook_requires_configured_valid_signature(monkeypatch):
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "")
    async with client() as c:
        missing = await c.post("/api/v1/billing/webhook", json={"event": "payment.captured"})
        assert missing.status_code == 503
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "hooksecret")
    async with client() as c:
        bad = await c.post("/api/v1/billing/webhook", json={"event": "payment.captured"})
        assert bad.status_code == 400


async def test_whatsapp_signed_low_rating_promotes_voice(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_app_secret", "wasecret")
    job_id, _ = await seed_job(status=CallStatus.WHATSAPP_SENT, attempt_count=0)
    payload = {
        "entry": [{"changes": [{"value": {"messages": [{
            "from": "919812345678", "type": "text", "text": {"body": "2"},
        }]}}]}],
    }
    body = json.dumps(payload).encode()
    sig = hmac.new(b"wasecret", body, hashlib.sha256).hexdigest()
    async with client() as c:
        unsigned = await c.post("/api/v1/webhooks/whatsapp/reply", content=body,
                                headers={"Content-Type": "application/json"})
        assert unsigned.status_code == 403
        signed = await c.post("/api/v1/webhooks/whatsapp/reply", content=body,
                              headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"})
        assert signed.status_code == 200, signed.text
    async with SessionLocal() as db:
        job = await db.get(CallJob, job_id)
        assert job.status == CallStatus.QUEUED


async def test_whatsapp_signed_high_rating_closes_with_review(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_app_secret", "wasecret")
    job_id, _ = await seed_job(status=CallStatus.WHATSAPP_SENT, attempt_count=0)
    payload = {
        "entry": [{"changes": [{"value": {"messages": [{
            "from": "919812345678", "type": "text", "text": {"body": "5"},
        }]}}]}],
    }
    body = json.dumps(payload).encode()
    sig = hmac.new(b"wasecret", body, hashlib.sha256).hexdigest()
    async with client() as c:
        signed = await c.post("/api/v1/webhooks/whatsapp/reply", content=body,
                              headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"})
        assert signed.status_code == 200, signed.text
    async with SessionLocal() as db:
        job = await db.get(CallJob, job_id)
        assert job.status == CallStatus.COMPLETED
        review = (await db.execute(select(CallReview).where(CallReview.call_job_id == job_id))).scalars().first()
        assert review is not None and review.rating == 5


async def test_stale_concurrency_slot_recovers():
    import time
    from app.redis_client import acquire_call_slot, get_redis
    op = "stale-op"
    r = get_redis()
    old = int((time.time() - 3600) * 1000)
    await r.zadd(f"active_calls:{op}", {"crashed-job": old})
    assert await acquire_call_slot(op, 1, "fresh-job") is True


async def test_csv_reupload_without_trip_code_is_idempotent():
    async with client() as c:
        data = await signup(c, "csvdupe@fleet.in")
        token = data["token"]
        csv_body = (
            "bus_number,route_name,driver_name,scheduled_arrival,actual_arrival,passenger_name,passenger_phone\n"
            "MH-01-AA-0001,A to B,Driver,2025-06-10 14:00:00,2025-06-10 14:10:00,Passenger,9876543210\n"
        )
        files = {"file": ("manifest.csv", csv_body, "text/csv")}
        first = await c.post("/api/v1/manifests/upload-csv", files=files, headers=auth(token))
        assert first.status_code == 200, first.text
        assert first.json()["total_jobs_created"] == 1
        second = await c.post("/api/v1/manifests/upload-csv", files=files, headers=auth(token))
        assert second.status_code == 200, second.text
        assert second.json()["total_jobs_created"] == 0


async def test_expired_whatsapp_job_falls_back_to_voice():
    from app.workers.dialer import promote_expired_whatsapp_jobs
    job_id, _ = await seed_job(status=CallStatus.WHATSAPP_SENT, attempt_count=0)
    async with SessionLocal() as db:
        job = await db.get(CallJob, job_id)
        job.updated_at = datetime.now(timezone.utc) - timedelta(hours=3)
        await db.commit()
        changed = await promote_expired_whatsapp_jobs(db, datetime.now(timezone.utc))
        assert changed == 1
    async with SessionLocal() as db:
        job = await db.get(CallJob, job_id)
        assert job.status == CallStatus.QUEUED


async def test_answered_call_without_media_stream_is_not_marked_completed():
    job_id, _ = await seed_job(media_stream_connected=False)
    async with client() as c:
        resp = await c.post(f"/api/v1/webhooks/plivo/hangup?call_job_id={job_id}", data={
            "Duration": "30", "BillDuration": "60", "HangupCause": "NORMAL_CLEARING",
        })
        assert resp.status_code == 200, resp.text
    async with SessionLocal() as db:
        job = await db.get(CallJob, job_id)
        assert job.status == CallStatus.QUEUED  # stream failure is retried, not fake-positive feedback
        assert job.connected_seconds == 0


def test_india_voice_billing_rounds_to_30_second_pulses():
    from app.workers.call_lifecycle import round_up_billing_pulse
    assert round_up_billing_pulse(0) == 0
    assert round_up_billing_pulse(1) == 30
    assert round_up_billing_pulse(30) == 30
    assert round_up_billing_pulse(31) == 60
    assert round_up_billing_pulse(61) == 90


async def test_billed_usage_accumulates_retry_attempts_without_duplicate_uuid():
    from app.workers.call_lifecycle import record_billed_usage
    job_id, _ = await seed_job(status=CallStatus.DIALING)
    async with SessionLocal() as db:
        job = await db.get(CallJob, job_id)
        job.plivo_call_uuid = "call-a"
        assert record_billed_usage(job, billed_duration_seconds=30, call_uuid="call-a") == 30
        assert record_billed_usage(job, billed_duration_seconds=30, call_uuid="call-a") == 0
        assert record_billed_usage(job, billed_duration_seconds=60, call_uuid="call-a") == 30
        job.attempt_billed_seconds = 0
        job.plivo_call_uuid = "call-b"  # retry attempt
        assert record_billed_usage(job, billed_duration_seconds=30, call_uuid="call-b") == 30
        assert job.billed_seconds == 90
        assert job.billed_call_amounts == {"call-a": 60, "call-b": 30}


async def test_prepaid_minute_balance_blocks_dialing():
    from app.workers.dialer import quota_exhausted
    job_id, op_id = await seed_job(status=CallStatus.QUEUED)
    async with SessionLocal() as db:
        op = await db.get(Operator, op_id)
        op.minute_credit_seconds = 30
        job = await db.get(CallJob, job_id)
        job.status = CallStatus.COMPLETED
        job.billed_seconds = 30
        await db.commit()
        assert await quota_exhausted(db, op) is True


def test_plivo_v3_signature_accepts_sdk_signed_post_and_ws(monkeypatch):
    from plivo.utils.signature_v3 import construct_get_url, construct_post_url, get_signature_v3
    from app.plivo_security import verify_plivo_signature
    monkeypatch.setattr(settings, "plivo_auth_token", "plivo-token")

    params = {"Duration": "12", "CallStatus": "completed"}
    post_url = "https://voice.example.com/api/v1/webhooks/plivo/hangup?call_job_id=abc"
    post_sig = get_signature_v3(b"plivo-token", construct_post_url(post_url, dict(params)), b"nonce").decode()
    assert verify_plivo_signature("POST", post_url, {
        "X-Plivo-Signature-V3": post_sig, "X-Plivo-Signature-V3-Nonce": "nonce",
    }, params) is True

    # Plivo signs stream upgrades using the http:// host/path form, not the
    # wss:// XML URL, and excludes any query string.
    ws_signed_url = "http://voice.example.com/ws/call/abc"
    ws_sig = get_signature_v3(b"plivo-token", construct_get_url(ws_signed_url, {}), b"nonce").decode()
    monkeypatch.setattr(settings, "public_base_url", "https://voice.example.com")
    from app.plivo_security import verify_plivo_ws_upgrade
    assert verify_plivo_ws_upgrade("abc", {
        "X-Plivo-Signature-V3": ws_sig, "X-Plivo-Signature-V3-Nonce": "nonce",
    }) is True
    assert verify_plivo_ws_upgrade("abc", {
        "X-Plivo-Signature-V3": "bad", "X-Plivo-Signature-V3-Nonce": "nonce",
    }) is False


def test_postgres_issue_tag_filter_uses_jsonb_containment():
    from sqlalchemy.dialects import postgresql
    from app.api.calls import issue_tag_filter

    sql = str(select(CallReview.id).where(
        issue_tag_filter("AC_COOLING", "postgresql")
    ).compile(dialect=postgresql.dialect()))
    assert "@>" in sql
    assert "LIKE" not in sql.upper()


async def test_reviews_issue_tag_filter_returns_only_matching_review():
    async with client() as c:
        data = await signup(c, "issue-filter@fleet.in")
        operator_id = data["user"]["operator_id"]

    async with SessionLocal() as db:
        bus = Bus(operator_id=operator_id, bus_number="MH-01-AC-1")
        db.add(bus)
        await db.flush()
        now = datetime.now(timezone.utc)
        trip = Trip(operator_id=operator_id, bus_id=bus.id, route_name="A to B", driver_name="Driver",
                    scheduled_arrival=now, actual_arrival=now)
        db.add(trip)
        await db.flush()
        job = CallJob(operator_id=operator_id, trip_id=trip.id, passenger_name="Passenger",
                      passenger_phone="+919812345678", scheduled_at=now, status=CallStatus.COMPLETED)
        db.add(job)
        await db.flush()
        db.add(CallReview(call_job_id=job.id, operator_id=operator_id, bus_id=bus.id,
                          rating=3, sentiment="NEUTRAL", issue_tags=["AC_COOLING", "CLEANLINESS"],
                          urgent_escalation=False, detected_language="hi-IN", transcript=[], ai_summary="AC issue"))
        await db.commit()

    async with client() as c:
        match = await c.get("/api/v1/calls/reviews?issue_tag=AC_COOLING", headers=auth(data["token"]))
        assert match.status_code == 200, match.text
        assert len(match.json()["items"]) == 1
        assert match.json()["items"][0]["issue_tags"] == ["AC_COOLING", "CLEANLINESS"]

        miss = await c.get("/api/v1/calls/reviews?issue_tag=RASH_DRIVING", headers=auth(data["token"]))
        assert miss.status_code == 200, miss.text
        assert miss.json()["items"] == []


async def test_reviews_pagination_and_ist_date_filter():
    async with client() as c:
        data = await signup(c, "review-pagination@fleet.in")
        operator_id = data["user"]["operator_id"]

    async with SessionLocal() as db:
        bus = Bus(operator_id=operator_id, bus_number="MH-01-PAGE-1")
        db.add(bus)
        await db.flush()
        now = datetime.now(timezone.utc)
        trip = Trip(operator_id=operator_id, bus_id=bus.id, route_name="A to B", driver_name="Driver",
                    scheduled_arrival=now, actual_arrival=now)
        db.add(trip)
        await db.flush()
        times = [
            datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc),  # 11 Dec 01:30 IST
            datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc),  # 11 Dec 15:30 IST
            datetime(2026, 12, 11, 19, 0, tzinfo=timezone.utc),  # 12 Dec 00:30 IST
        ]
        for index, created_at in enumerate(times):
            job = CallJob(operator_id=operator_id, trip_id=trip.id, passenger_name=f"Passenger {index}",
                          passenger_phone=f"+9198123456{index}0", scheduled_at=now, status=CallStatus.COMPLETED)
            db.add(job)
            await db.flush()
            db.add(CallReview(call_job_id=job.id, operator_id=operator_id, bus_id=bus.id,
                              rating=4, sentiment="POSITIVE", issue_tags=[], created_at=created_at,
                              urgent_escalation=False, detected_language="hi-IN", transcript=[], ai_summary="ok"))
        await db.commit()

    async with client() as c:
        first = await c.get("/api/v1/calls/reviews?limit=2&offset=0", headers=auth(data["token"]))
        assert first.status_code == 200, first.text
        assert first.json()["total"] == 3
        assert len(first.json()["items"]) == 2

        last = await c.get("/api/v1/calls/reviews?limit=2&offset=2", headers=auth(data["token"]))
        assert last.status_code == 200, last.text
        assert last.json()["total"] == 3
        assert len(last.json()["items"]) == 1

        ist_day = await c.get("/api/v1/calls/reviews?date_from=2026-12-11&date_to=2026-12-11", headers=auth(data["token"]))
        assert ist_day.status_code == 200, ist_day.text
        assert ist_day.json()["total"] == 2
        assert len(ist_day.json()["items"]) == 2

        next_day = await c.get("/api/v1/calls/reviews?date_from=2026-12-12&date_to=2026-12-12", headers=auth(data["token"]))
        assert next_day.status_code == 200, next_day.text
        assert next_day.json()["total"] == 1
