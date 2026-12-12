"""Meta WhatsApp Cloud API webhook verification and inbound rating processing."""
import hashlib
import hmac
import logging
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_db
from ..models import CallJob, CallReview, CallStatus, Sentiment, TriggerReason, Trip

log = logging.getLogger(__name__)
router = APIRouter()


def _valid_hub_signature(body: bytes, header: str) -> bool:
    if not settings.whatsapp_app_secret or not header.startswith("sha256="):
        return False
    expected = hmac.new(settings.whatsapp_app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:])


@router.get("/whatsapp/reply")
async def whatsapp_verify(request: Request):
    """Meta webhook verification handshake."""
    if not settings.whatsapp_verify_token:
        raise HTTPException(503, "whatsapp verify token is not configured")
    mode = request.query_params.get("hub.mode")
    token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge", "")
    if mode == "subscribe" and hmac.compare_digest(token or "", settings.whatsapp_verify_token):
        return Response(content=challenge, media_type="text/plain")
    raise HTTPException(403, "invalid whatsapp verify token")


def _iter_rating_messages(payload: dict):
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            phone_number_id = (value.get("metadata") or {}).get("phone_number_id")
            if settings.whatsapp_phone_number_id and phone_number_id != settings.whatsapp_phone_number_id:
                continue
            for message in value.get("messages", []):
                text = ""
                if message.get("type") == "text":
                    text = message.get("text", {}).get("body", "")
                elif message.get("type") == "button":
                    text = message.get("button", {}).get("text", "") or message.get("button", {}).get("payload", "")
                elif message.get("type") == "interactive":
                    interactive = message.get("interactive", {})
                    reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
                    text = reply.get("title", "") or reply.get("id", "")
                match = re.search(r"(?<!\d)([1-5])(?!\d)", text)
                if match and message.get("from"):
                    yield message["from"], int(match.group(1)), text


def _normalize_inbound_phone(phone: str) -> str:
    digits = "".join(c for c in phone if c.isdigit())
    if len(digits) == 10:
        return f"+91{digits}"
    return f"+{digits}"


async def _record_positive_review(db: AsyncSession, job: CallJob, rating: int):
    existing = (await db.execute(select(CallReview.id).where(CallReview.call_job_id == job.id))).first()
    if existing:
        return
    trip = await db.get(Trip, job.trip_id)
    if not trip:
        return
    db.add(CallReview(
        call_job_id=job.id,
        operator_id=job.operator_id,
        bus_id=trip.bus_id,
        rating=rating,
        sentiment=Sentiment.POSITIVE,
        issue_tags=["NONE"],
        urgent_escalation=False,
        detected_language=job.preferred_language if job.preferred_language != "auto" else "hi-IN",
        transcript=[{
            "speaker": "passenger",
            "text": f"WhatsApp feedback rating: {rating}/5",
            "timestamp_ms": 0,
        }],
        ai_summary=f"Passenger submitted a {rating}/5 rating through WhatsApp; no voice follow-up was needed.",
    ))


@router.post("/whatsapp/reply")
async def whatsapp_reply(request: Request, db: AsyncSession = Depends(get_db)):
    """Signed Meta inbound webhook. Low ratings promote the job to voice."""
    if not settings.whatsapp_app_secret:
        raise HTTPException(503, "whatsapp app secret is not configured")
    body = await request.body()
    if not _valid_hub_signature(body, request.headers.get("X-Hub-Signature-256", "")):
        raise HTTPException(403, "invalid whatsapp webhook signature")
    payload = await request.json()

    results = []
    for raw_phone, rating, text in _iter_rating_messages(payload):
        phone = _normalize_inbound_phone(raw_phone)
        jobs = (await db.execute(
            select(CallJob).where(
                CallJob.passenger_phone == phone,
                CallJob.status == CallStatus.WHATSAPP_SENT,
            ).order_by(CallJob.created_at.desc()).limit(2)
        )).scalars().all()
        if len(jobs) != 1:
            # A phone number is not globally tenant-unique. Never let an inbound
            # reply mutate another tenant when attribution is ambiguous.
            reason = "no pending whatsapp job" if not jobs else "ambiguous phone across tenants"
            results.append({"phone": phone, "handled": False, "reason": reason})
            continue
        job = jobs[0]

        if rating <= 3:
            job.status = CallStatus.QUEUED
            job.trigger_reason = TriggerReason.LOW_WHATSAPP_RATING
            job.scheduled_at = datetime.now(timezone.utc)
            job.updated_at = datetime.now(timezone.utc)
            await db.commit()
            results.append({"phone": phone, "handled": True, "promoted": True})
        else:
            await _record_positive_review(db, job, rating)
            job.status = CallStatus.COMPLETED
            job.connected_seconds = 0
            job.billed_seconds = 0
            job.updated_at = datetime.now(timezone.utc)
            try:
                await db.commit()
            except IntegrityError:
                await db.rollback()
                results.append({"phone": phone, "handled": True, "promoted": False, "idempotent": True})
            else:
                results.append({"phone": phone, "handled": True, "promoted": False})

    return {"ok": True, "results": results}
