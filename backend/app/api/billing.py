"""Razorpay subscription billing: plan catalog, order creation, payment
verification, and webhook-driven plan activation.

Standard Razorpay checkout flow:
  1. dashboard calls POST /billing/order -> creates order, gets order_id + key_id
  2. Razorpay Checkout.js collects payment in the browser
  3. checkout posts back payment_id + signature -> POST /billing/verify
  4. Razorpay ALSO fires /billing/webhook asynchronously (defense in depth)
"""
import hashlib
import hmac
import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import get_current_user
from ..config import settings
from ..database import get_db
from ..models import PLAN_PRICES_INR, PLAN_QUOTAS, Operator, PlanTier, User, UserRole

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/billing", tags=["billing"])

RZP_BASE = "https://api.razorpay.com/v1"


def _rzp_configured() -> bool:
    return bool(settings.razorpay_key_id and settings.razorpay_key_secret)


@router.get("/plans")
async def list_plans(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    operator = await db.get(Operator, user.operator_id)
    plans = []
    for tier in PlanTier:
        plans.append({
            "tier": tier.value,
            "price_inr_monthly": PLAN_PRICES_INR[tier],
            "monthly_minutes": PLAN_QUOTAS[tier],
            "effective_rate_per_minute": round(PLAN_PRICES_INR[tier] / PLAN_QUOTAS[tier], 2) if PLAN_QUOTAS[tier] else 0,
            "current": tier == operator.plan_tier,
        })
    return {"plans": plans, "razorpay_key_id": settings.razorpay_key_id or None}


class OrderRequest(BaseModel):
    plan_tier: str


@router.post("/order")
async def create_order(payload: OrderRequest, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    """Create a Razorpay order for a plan upgrade."""
    if user.role == UserRole.VIEWER:
        raise HTTPException(403, "viewers cannot manage billing")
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
    async with httpx.AsyncClient(
        auth=(settings.razorpay_key_id, settings.razorpay_key_secret), timeout=15
    ) as client:
        resp = await client.post(f"{RZP_BASE}/orders", json={
            "amount": amount_paise,
            "currency": "INR",
            "receipt": f"{operator.slug}-{tier.value.lower()}",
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
    operator = await db.get(Operator, operator_id)
    if operator:
        operator.plan_tier = tier
        operator.monthly_minute_quota = PLAN_QUOTAS[tier]
        await db.commit()
        log.info("operator %s upgraded to %s", operator.slug, tier.value)


@router.post("/verify")
async def verify_payment(payload: VerifyRequest, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)):
    """Verify the checkout signature (razorpay_order_id|razorpay_payment_id HMAC)
    and activate the plan for the caller's own tenant."""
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
    await _activate_plan(db, user.operator_id, tier)
    return {"activated": True, "plan_tier": tier.value}


@router.post("/webhook")
async def razorpay_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """Razorpay server-to-server webhook. Verifies X-Razorpay-Signature over the raw body."""
    body = await request.body()
    if settings.razorpay_webhook_secret:
        signature = request.headers.get("X-Razorpay-Signature", "")
        expected = hmac.new(
            settings.razorpay_webhook_secret.encode(), body, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise HTTPException(400, "webhook signature verification failed")

    payload = await request.json()
    event = payload.get("event")
    if event in ("payment.captured", "order.paid"):
        entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
        notes = entity.get("notes") or payload.get("payload", {}).get("order", {}).get("entity", {}).get("notes", {})
        operator_id = notes.get("operator_id")
        plan_tier = notes.get("plan_tier")
        if operator_id and plan_tier:
            try:
                await _activate_plan(db, operator_id, PlanTier(plan_tier))
            except ValueError:
                log.warning("webhook with unknown plan tier: %s", plan_tier)
    return {"ok": True}
