"""Razorpay prepaid minute-pack billing: catalog, order creation, payment
verification, and webhook-driven minute-credit activation.

Security model: the browser signature is necessary but not sufficient. Before
crediting minutes, the server fetches the Razorpay order and payment and checks tenant,
tier, amount, currency, order linkage, and captured status against the local
idempotent billing_payments record.
"""
import hashlib
import hmac
import logging
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import get_current_user
from ..config import settings
from ..database import get_db
from ..redis_client import fixed_window_allow
from ..models import (MINIMUM_BILLABLE_SECONDS_PER_ANSWERED_CALL, PLAN_PRICES_INR,
                      PLAN_QUOTAS, STANDARD_VOICE_RATE_PER_MINUTE_INR,
                      BillingPayment, Operator, PaymentStatus, PlanTier, User,
                      UserRole)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/billing", tags=["billing"])

RZP_BASE = "https://api.razorpay.com/v1"


def _rzp_configured() -> bool:
    return bool(settings.razorpay_key_id and settings.razorpay_key_secret)


async def _rzp_get(path: str) -> dict:
    async with httpx.AsyncClient(
        auth=(settings.razorpay_key_id, settings.razorpay_key_secret), timeout=15
    ) as client:
        resp = await client.get(f"{RZP_BASE}{path}")
    if resp.status_code >= 400:
        log.error("razorpay GET %s failed: %s", path, resp.status_code)
        raise HTTPException(502, "payment gateway verification error")
    return resp.json()


@router.get("/plans")
async def list_plans(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    operator = await db.get(Operator, user.operator_id)
    plans = []
    for tier in PlanTier:
        plans.append({
            "tier": tier.value,
            "price_inr": PLAN_PRICES_INR[tier],
            "price_inr_monthly": PLAN_PRICES_INR[tier],  # legacy field; packs are one-time
            "minutes": PLAN_QUOTAS[tier],
            "monthly_minutes": PLAN_QUOTAS[tier],  # legacy field; packs do not expire monthly
            "effective_rate_per_minute": round(PLAN_PRICES_INR[tier] / PLAN_QUOTAS[tier], 2) if PLAN_QUOTAS[tier] else 0,
            "standard_rate_per_minute": STANDARD_VOICE_RATE_PER_MINUTE_INR,
            "minimum_billable_seconds": MINIMUM_BILLABLE_SECONDS_PER_ANSWERED_CALL,
            "current": tier == operator.plan_tier,
        })
    return {"plans": plans, "razorpay_key_id": settings.razorpay_key_id or None}


class OrderRequest(BaseModel):
    plan_tier: str


@router.post("/order")
async def create_order(payload: OrderRequest, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    """Create a Razorpay order for a prepaid minute pack and persist it for verification."""
    if user.role == UserRole.VIEWER:
        raise HTTPException(403, "viewers cannot manage billing")
    if not await fixed_window_allow(f"billing-order:{user.operator_id}", limit=10, window_seconds=3600):
        raise HTTPException(429, "billing order rate limit exceeded")
    if not _rzp_configured():
        raise HTTPException(503, "payment gateway not configured — set RAZORPAY_KEY_ID/SECRET")
    try:
        tier = PlanTier(payload.plan_tier)
    except ValueError:
        raise HTTPException(422, "unknown plan tier")
    if tier == PlanTier.TRIAL:
        raise HTTPException(422, "trial plan is free; no payment needed")

    operator = await db.get(Operator, user.operator_id)
    amount_paise = PLAN_PRICES_INR[tier] * 100
    existing = (await db.execute(select(BillingPayment).where(
        BillingPayment.operator_id == operator.id,
        BillingPayment.plan_tier == tier,
        BillingPayment.status == PaymentStatus.CREATED,
    ).order_by(BillingPayment.created_at.desc()))).scalars().first()
    if existing:
        return {
            "order_id": existing.order_id,
            "amount_paise": existing.amount_paise,
            "currency": existing.currency,
            "key_id": settings.razorpay_key_id,
            "plan_tier": tier.value,
            "idempotent": True,
        }
    async with httpx.AsyncClient(
        auth=(settings.razorpay_key_id, settings.razorpay_key_secret), timeout=15
    ) as client:
        resp = await client.post(f"{RZP_BASE}/orders", json={
            "amount": amount_paise,
            "currency": "INR",
            "receipt": f"{operator.slug[:16]}-{tier.value.lower()}-{uuid4().hex[:12]}"[:40],
            "notes": {
                "operator_id": operator.id,
                "plan_tier": tier.value,
                "user_email": user.email,
            },
        })
    if resp.status_code >= 400:
        log.error("razorpay order creation failed: %s", resp.text)
        raise HTTPException(502, "payment gateway error")
    order = resp.json()

    db.add(BillingPayment(
        operator_id=operator.id,
        order_id=order["id"],
        plan_tier=tier,
        amount_paise=amount_paise,
        currency="INR",
        status=PaymentStatus.CREATED,
    ))
    await db.commit()

    return {
        "order_id": order["id"],
        "amount_paise": amount_paise,
        "currency": "INR",
        "key_id": settings.razorpay_key_id,
        "plan_tier": tier.value,
    }


class VerifyRequest(BaseModel):
    order_id: str
    payment_id: str
    signature: str
    plan_tier: str


async def _activate_plan(db: AsyncSession, operator_id: str, tier: PlanTier):
    """Credit a successfully paid prepaid minute pack.

    Minute packs do not expire. Re-buying the same or another pack adds more
    lifetime credit, while the tier fields record the most recent pack for
    display/reporting.
    """
    operator = await db.get(Operator, operator_id)
    if operator:
        added_seconds = PLAN_QUOTAS[tier] * 60
        await db.execute(
            update(Operator).where(Operator.id == operator_id).values(
                plan_tier=tier,
                monthly_minute_quota=PLAN_QUOTAS[tier],
                minute_credit_seconds=Operator.minute_credit_seconds + added_seconds,
                plan_expires_at=None,
            )
        )
        log.info(
            "operator %s credited %s minutes from %s pack",
            operator.slug, PLAN_QUOTAS[tier], tier.value,
        )


async def _payment_record(db: AsyncSession, order_id: str) -> BillingPayment | None:
    return (await db.execute(
        select(BillingPayment).where(BillingPayment.order_id == order_id)
    )).scalars().first()


def _validate_order(order: dict, record: BillingPayment):
    if order.get("id") != record.order_id:
        raise HTTPException(400, "razorpay order mismatch")
    if int(order.get("amount") or 0) != record.amount_paise:
        raise HTTPException(400, "razorpay order amount mismatch")
    if order.get("currency") != record.currency:
        raise HTTPException(400, "razorpay currency mismatch")
    notes = order.get("notes") or {}
    if notes.get("operator_id") != record.operator_id:
        raise HTTPException(400, "razorpay order tenant mismatch")
    if notes.get("plan_tier") != record.plan_tier.value:
        raise HTTPException(400, "razorpay order plan mismatch")


def _validate_payment(payment: dict, record: BillingPayment, payment_id: str | None = None):
    if payment_id and payment.get("id") != payment_id:
        raise HTTPException(400, "razorpay payment mismatch")
    if payment.get("order_id") != record.order_id:
        raise HTTPException(400, "payment is not linked to this order")
    if int(payment.get("amount") or 0) != record.amount_paise:
        raise HTTPException(400, "payment amount does not match plan price")
    if payment.get("currency") != record.currency:
        raise HTTPException(400, "payment currency mismatch")
    if payment.get("status") != "captured" and payment.get("captured") is not True:
        raise HTTPException(400, "payment is not captured")


async def _mark_captured(db: AsyncSession, record: BillingPayment, payment_id: str | None = None):
    """Atomically claim first capture so verify+webhook races cannot double-credit."""
    values = {"status": PaymentStatus.CAPTURED}
    if payment_id:
        values["payment_id"] = payment_id
    result = await db.execute(
        update(BillingPayment).where(
            BillingPayment.id == record.id,
            BillingPayment.status != PaymentStatus.CAPTURED,
        ).values(**values)
    )
    first_capture = result.rowcount == 1
    if first_capture:
        await _activate_plan(db, record.operator_id, record.plan_tier)
    elif payment_id and not record.payment_id:
        await db.execute(
            update(BillingPayment).where(
                BillingPayment.id == record.id,
                BillingPayment.payment_id.is_(None),
            ).values(payment_id=payment_id)
        )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await _payment_record(db, record.order_id)
        if existing and existing.status == PaymentStatus.CAPTURED:
            return
        raise HTTPException(409, "payment is already being processed")


@router.post("/verify")
async def verify_payment(payload: VerifyRequest, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)):
    """Verify checkout signature plus server-side Razorpay order/payment state."""
    if user.role == UserRole.VIEWER:
        raise HTTPException(403, "viewers cannot manage billing")
    if not _rzp_configured():
        raise HTTPException(503, "payment gateway not configured")
    expected = hmac.new(
        settings.razorpay_key_secret.encode(),
        f"{payload.order_id}|{payload.payment_id}".encode(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, payload.signature):
        raise HTTPException(400, "payment signature verification failed")
    try:
        tier = PlanTier(payload.plan_tier)
    except ValueError:
        raise HTTPException(422, "unknown plan tier")

    record = await _payment_record(db, payload.order_id)
    if not record or record.operator_id != user.operator_id or record.plan_tier != tier:
        raise HTTPException(400, "unknown or mismatched billing order")

    if record.status == PaymentStatus.CAPTURED and record.payment_id == payload.payment_id:
        return {"activated": True, "plan_tier": tier.value, "idempotent": True}

    order, payment = await _rzp_get(f"/orders/{payload.order_id}"), await _rzp_get(f"/payments/{payload.payment_id}")
    _validate_order(order, record)
    _validate_payment(payment, record, payload.payment_id)
    await _mark_captured(db, record, payload.payment_id)
    return {"activated": True, "plan_tier": tier.value}


@router.post("/webhook")
async def razorpay_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """Razorpay server-to-server webhook. Signature is mandatory in every environment."""
    if not settings.razorpay_webhook_secret:
        raise HTTPException(503, "razorpay webhook secret is not configured")
    body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature", "")
    expected = hmac.new(
        settings.razorpay_webhook_secret.encode(), body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(400, "webhook signature verification failed")

    payload = await request.json()
    event = payload.get("event")
    if event == "payment.captured":
        entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
        order_id = entity.get("order_id")
        payment_id = entity.get("id")
        if not order_id or not payment_id:
            return {"ok": True}
        record = await _payment_record(db, order_id)
        if not record:
            log.warning("razorpay webhook for unknown order %s", order_id)
            return {"ok": True}
        _validate_payment(entity, record, payment_id)
        await _mark_captured(db, record, payment_id)
    elif event == "order.paid":
        entity = payload.get("payload", {}).get("order", {}).get("entity", {})
        order_id = entity.get("id")
        if not order_id or entity.get("status") != "paid":
            return {"ok": True}
        record = await _payment_record(db, order_id)
        if record:
            _validate_order(entity, record)
            await _mark_captured(db, record)
    elif event == "payment.failed":
        entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
        order_id = entity.get("order_id")
        if order_id:
            record = await _payment_record(db, order_id)
            if record and record.status == PaymentStatus.CREATED:
                record.status = PaymentStatus.FAILED
                record.payment_id = entity.get("id")
                await db.commit()
    return {"ok": True}
