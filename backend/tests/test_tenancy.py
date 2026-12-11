"""SaaS tenancy tests: auth flows, cross-tenant isolation, role enforcement,
quota blocking, and billing signature verification."""
import hashlib
import hmac as hmac_mod
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.models import Bus, CallJob, CallReview, CallStatus, Operator, RoutingMode, Sentiment, Trip


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def signup(c, name="Sharma Transports", email="anil@sharma.in"):
    resp = await c.post("/api/v1/auth/signup", json={
        "operator_name": name, "full_name": "Anil Sharma",
        "email": email, "password": "password123",
    })
    return resp


def auth(token):
    return {"Authorization": f"Bearer {token}"}


async def test_signup_login_me_flow():
    async with client() as c:
        r = await signup(c)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["user"]["operator_name"] == "Sharma Transports"
        assert data["user"]["role"] == "OWNER"
        token = data["token"]

        # duplicate email rejected
        r2 = await signup(c)
        assert r2.status_code == 409

        # login with correct and wrong passwords
        r3 = await c.post("/api/v1/auth/login", json={"email": "anil@sharma.in", "password": "password123"})
        assert r3.status_code == 200
        r4 = await c.post("/api/v1/auth/login", json={"email": "anil@sharma.in", "password": "wrongpass1"})
        assert r4.status_code == 401

        # /me
        r5 = await c.get("/api/v1/auth/me", headers=auth(token))
        assert r5.status_code == 200
        assert r5.json()["email"] == "anil@sharma.in"

        # no token -> 401
        r6 = await c.get("/api/v1/auth/me")
        assert r6.status_code == 401


async def test_new_tenant_starts_on_trial_with_quota():
    async with client() as c:
        r = await signup(c, email="trial@test.in")
        token = r.json()["token"]
        usage = (await c.get("/api/v1/analytics/usage", headers=auth(token))).json()
        assert usage["plan_tier"] == "TRIAL"
        assert usage["monthly_minute_quota"] == 50
        assert usage["minute_balance_minutes"] == 50.0
        assert usage["minutes_used"] == 0.0


async def _seed_review_for_operator(operator_id: str):
    async with SessionLocal() as db:
        bus = Bus(operator_id=operator_id, bus_number="MH-99-XX-0001")
        db.add(bus)
        await db.flush()
        now = datetime.now(timezone.utc)
        trip = Trip(operator_id=operator_id, bus_id=bus.id, route_name="Secret Route",
                    driver_name="Secret Driver", scheduled_arrival=now, actual_arrival=now)
        db.add(trip)
        await db.flush()
        job = CallJob(operator_id=operator_id, trip_id=trip.id, passenger_name="Secret Passenger",
                      passenger_phone="+919999999999", scheduled_at=now, status=CallStatus.COMPLETED,
                      connected_seconds=40)
        db.add(job)
        await db.flush()
        db.add(CallReview(call_job_id=job.id, operator_id=operator_id, bus_id=bus.id, rating=2,
                          sentiment=Sentiment.NEGATIVE, issue_tags=["CLEANLINESS"],
                          transcript=[], ai_summary="secret data"))
        await db.commit()
        return job.id


async def test_cross_tenant_isolation():
    """Tenant B must never see tenant A's calls, reviews, or analytics."""
    async with client() as c:
        ra = await signup(c, name="Fleet A", email="a@fleet.in")
        rb = await signup(c, name="Fleet B", email="b@fleet.in")
        token_a, token_b = ra.json()["token"], rb.json()["token"]

        # tenant A gets some data straight in the DB
        op_a = ra.json()["user"]["operator_id"]
        job_id = await _seed_review_for_operator(op_a)

        # A sees it
        reviews_a = (await c.get("/api/v1/calls/reviews", headers=auth(token_a))).json()
        assert len(reviews_a["items"]) == 1
        assert reviews_a["items"][0]["passenger_name"] == "Secret Passenger"

        # B sees nothing
        reviews_b = (await c.get("/api/v1/calls/reviews", headers=auth(token_b))).json()
        assert reviews_b["items"] == []
        jobs_b = (await c.get("/api/v1/calls", headers=auth(token_b))).json()
        assert jobs_b == []
        lb_b = (await c.get("/api/v1/analytics/fleet-leaderboard", headers=auth(token_b))).json()
        assert lb_b == []

        # B cannot fetch A's recording url even with the exact job id
        r = await c.get(f"/api/v1/calls/{job_id}/audio-url", headers=auth(token_b))
        assert r.status_code == 404

        # B cannot update beyond its own tenant (there is no cross-tenant endpoint anymore)
        me_b = (await c.get("/api/v1/operators/me", headers=auth(token_b))).json()
        assert me_b["name"] == "Fleet B"


async def test_viewer_role_restrictions():
    async with client() as c:
        r = await signup(c, email="owner@fleet.in")
        token = r.json()["token"]

        # owner invites a viewer
        ri = await c.post("/api/v1/auth/invite", headers=auth(token), json={
            "email": "viewer@fleet.in", "full_name": "Ved Viewer", "password": "viewer123", "role": "VIEWER",
        })
        assert ri.status_code == 200

        rl = await c.post("/api/v1/auth/login", json={"email": "viewer@fleet.in", "password": "viewer123"})
        vtoken = rl.json()["token"]

        # viewer can read analytics but not place test calls or change settings
        assert (await c.get("/api/v1/analytics/overview", headers=auth(vtoken))).status_code == 200
        rt = await c.post("/api/v1/calls/test-call", headers=auth(vtoken), json={
            "passenger_name": "X", "passenger_phone": "+919812345678",
            "route_name": "A to B", "bus_number": "MH-01-XX-0001"})
        assert rt.status_code == 403
        rp = await c.patch("/api/v1/operators/me", headers=auth(vtoken), json={"max_cps": 5})
        assert rp.status_code == 403


async def test_quota_blocks_dialing():
    """An operator whose prepaid minute credit is exhausted gets no new dials."""
    from app.workers.dialer import dial_due_jobs

    async with client() as c:
        r = await signup(c, email="quota@fleet.in")
        op_id = r.json()["user"]["operator_id"]

    async with SessionLocal() as db:
        op = await db.get(Operator, op_id)
        op.minute_credit_seconds = 60  # 1 lifetime minute only
        bus = Bus(operator_id=op_id, bus_number="MH-01-QQ-0001")
        db.add(bus)
        await db.flush()
        now = datetime.now(timezone.utc)
        trip = Trip(operator_id=op_id, bus_id=bus.id, route_name="A to B", driver_name="D",
                    scheduled_arrival=now, actual_arrival=now)
        db.add(trip)
        await db.flush()
        # an old completed call that already burned 2 lifetime minutes
        db.add(CallJob(operator_id=op_id, trip_id=trip.id, passenger_name="Old",
                       passenger_phone="+919000000001", scheduled_at=now - timedelta(hours=2),
                       status=CallStatus.COMPLETED, billed_seconds=120))
        # a fresh due job that wants to dial
        db.add(CallJob(operator_id=op_id, trip_id=trip.id, passenger_name="New",
                       passenger_phone="+919000000002", scheduled_at=now - timedelta(minutes=1),
                       status=CallStatus.QUEUED))
        await db.commit()

    class NoopHTTP:
        async def post(self, url, json):
            raise AssertionError("dialer must not attempt any call when quota is exhausted")

    dialed = await dial_due_jobs(http_client=NoopHTTP())
    assert dialed == 0

    async with SessionLocal() as db:
        from sqlalchemy import select
        job = (await db.execute(select(CallJob).where(CallJob.passenger_name == "New"))).scalars().first()
        assert job.status == CallStatus.QUEUED  # still waiting, not failed


async def test_billing_verify_signature(monkeypatch):
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_key")
    monkeypatch.setattr(settings, "razorpay_key_secret", "secret123")

    async with client() as c:
        r = await signup(c, email="billing@fleet.in")
        token = r.json()["token"]
        operator_id = r.json()["user"]["operator_id"]

        order_id, payment_id = "order_abc", "pay_xyz"
        good_sig = hmac_mod.new(b"secret123", f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()

        from app.models import BillingPayment, PaymentStatus, PlanTier
        async with SessionLocal() as db:
            db.add(BillingPayment(
                operator_id=operator_id, order_id=order_id, plan_tier=PlanTier.STARTER,
                amount_paise=160000, currency="INR", status=PaymentStatus.CREATED,
            ))
            await db.commit()

        import app.api.billing as billing_api
        async def fake_rzp_get(path):
            if path == f"/orders/{order_id}":
                return {
                    "id": order_id, "amount": 160000, "currency": "INR",
                    "notes": {"operator_id": operator_id, "plan_tier": "STARTER"},
                }
            if path == f"/payments/{payment_id}":
                return {
                    "id": payment_id, "order_id": order_id, "amount": 160000,
                    "currency": "INR", "status": "captured", "captured": True,
                }
            raise AssertionError(path)
        monkeypatch.setattr(billing_api, "_rzp_get", fake_rzp_get)

        # bad signature rejected before any gateway lookup or activation
        bad = await c.post("/api/v1/billing/verify", headers=auth(token), json={
            "order_id": order_id, "payment_id": payment_id, "signature": "deadbeef", "plan_tier": "STARTER"})
        assert bad.status_code == 400

        # tier substitution is rejected even with a valid Razorpay checkout signature
        substituted = await c.post("/api/v1/billing/verify", headers=auth(token), json={
            "order_id": order_id, "payment_id": payment_id, "signature": good_sig, "plan_tier": "ENTERPRISE"})
        assert substituted.status_code == 400

        # correct order/payment metadata credits the purchased minute pack
        ok = await c.post("/api/v1/billing/verify", headers=auth(token), json={
            "order_id": order_id, "payment_id": payment_id, "signature": good_sig, "plan_tier": "STARTER"})
        assert ok.status_code == 200, ok.text

        usage = (await c.get("/api/v1/analytics/usage", headers=auth(token))).json()
        assert usage["plan_tier"] == "STARTER"
        assert usage["monthly_minute_quota"] == 550  # 50 trial + 500 purchased lifetime minutes
        assert usage["minute_balance_minutes"] == 550.0

        # plans catalog renders
        plans = (await c.get("/api/v1/billing/plans", headers=auth(token))).json()["plans"]
        assert len(plans) == 4
        assert any(p["current"] and p["tier"] == "STARTER" for p in plans)


async def test_manifest_ingest_requires_auth_and_scopes_tenant():
    async with client() as c:
        now = datetime.now(timezone.utc).isoformat()
        payload = {
            "bus_number": "MH-01-AA-0001", "route_name": "A to B", "driver_name": "D",
            "scheduled_arrival": now, "actual_arrival": now,
            "passengers": [{"passenger_name": "P1", "passenger_phone": "9876543210"}],
        }
        anon = await c.post("/api/v1/manifests/ingest", json=payload)
        assert anon.status_code == 401

        r = await signup(c, email="ingest@fleet.in")
        token = r.json()["token"]
        ok = await c.post("/api/v1/manifests/ingest", json=payload, headers=auth(token))
        assert ok.status_code == 200, ok.text
        assert ok.json()["jobs_created"] == 1
