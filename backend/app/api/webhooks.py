import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_db
from ..models import CallJob, CallStatus
from ..workers.scheduler import compute_retry_at

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


def verify_plivo_signature(request: Request) -> bool:
    """Verify Plivo's X-Plivo-Signature-V2 header.

    signature = base64(HMAC-SHA256(auth_token, request_url + nonce))
    Skipped only when no auth token is configured (pure local dev).
    """
    if not settings.plivo_auth_token:
        return True
    import base64
    import hashlib
    import hmac as hmac_mod
    signature = request.headers.get("X-Plivo-Signature-V2", "")
    nonce = request.headers.get("X-Plivo-Signature-V2-Nonce", "")
    if not signature or not nonce:
        log.warning("plivo webhook missing signature headers")
        return False
    # Plivo signs the public URL it dialed (scheme://host+path, no query string) —
    # behind tunnels/proxies request.url shows the internal address, so reconstruct
    # from the configured public base instead of trusting the incoming request URL.
    url = settings.public_base_url.rstrip("/") + request.url.path
    expected = base64.b64encode(
        hmac_mod.new(settings.plivo_auth_token.encode(), (url + nonce).encode(), hashlib.sha256).digest()
    ).decode()
    return hmac_mod.compare_digest(expected, signature)


@router.api_route("/plivo/answer", methods=["GET", "POST"])
async def plivo_answer(request: Request, call_job_id: str):
    """Plivo answer URL: instruct the call to open a bidirectional audio stream."""
    host = settings.public_base_url.replace("https://", "").replace("http://", "").rstrip("/")
    ws_url = f"wss://{host}/ws/call/{call_job_id}"
    if settings.public_base_url.startswith("http://"):
        ws_url = f"ws://{host}/ws/call/{call_job_id}"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f'<Stream bidirectional="true" keepCallAlive="true" '
        f'contentType="audio/x-mulaw;rate=8000">{ws_url}</Stream>'
        "</Response>"
    )
    return Response(content=xml, media_type="application/xml")


@router.api_route("/plivo/hangup", methods=["GET", "POST"])
async def plivo_hangup(request: Request, call_job_id: str, db: AsyncSession = Depends(get_db)):
    """Plivo hangup callback: update final status, apply retry logic for short drops."""
    if not verify_plivo_signature(request):
        from fastapi import HTTPException
        raise HTTPException(403, "invalid plivo signature")
    form = dict(await request.form()) if request.method == "POST" else dict(request.query_params)
    log.info("hangup callback for job %s: %s", call_job_id, {k: v for k, v in form.items() if k in ("CallStatus", "Duration", "HangupCause")})

    job = await db.get(CallJob, call_job_id)
    if not job:
        return {"ok": False}

    hangup_cause = (form.get("HangupCause") or form.get("CallStatus") or "").upper()
    duration = int(form.get("Duration") or form.get("BillDuration") or 0)

    if job.status in (CallStatus.COMPLETED, CallStatus.SHORT_DROP):
        return {"ok": True}  # websocket finalizer already handled it

    no_answer = hangup_cause in ("NO_ANSWER", "BUSY", "NO USER RESPONSE", "CALL_REJECTED", "USER_BUSY")
    connected = duration or job.connected_seconds

    if no_answer or connected < settings.min_connected_seconds_for_review:
        if job.attempt_count < settings.max_attempts:
            job.status = CallStatus.QUEUED
            job.scheduled_at = compute_retry_at()
            log.info("rescheduling job %s for retry at %s", job.id, job.scheduled_at)
        else:
            job.status = CallStatus.NO_ANSWER if no_answer else CallStatus.SHORT_DROP
    elif job.status not in (CallStatus.COMPLETED,):
        job.status = CallStatus.COMPLETED
        job.connected_seconds = max(job.connected_seconds, connected)

    job.updated_at = datetime.now(timezone.utc)
    await db.commit()
    return {"ok": True}


@router.post("/whatsapp/reply")
async def whatsapp_reply(request: Request, db: AsyncSession = Depends(get_db)):
    """Inbound WhatsApp rating reply webhook.

    Payload: {"phone": "+91...", "rating": 1-5, "body": "..."}
    Rating <= 3 promotes the matching WHATSAPP_SENT job to QUEUED for a voice call.
    """
    payload = await request.json()
    phone = payload.get("phone", "")
    rating = int(payload.get("rating", 5))

    from sqlalchemy import select
    job = (await db.execute(
        select(CallJob).where(
            CallJob.passenger_phone == phone,
            CallJob.status == CallStatus.WHATSAPP_SENT,
        ).order_by(CallJob.created_at.desc()).limit(1)
    )).scalars().first()
    if not job:
        return {"ok": True, "promoted": False, "reason": "no pending whatsapp job"}

    if rating <= 3:
        from ..models import TriggerReason
        job.status = CallStatus.QUEUED
        job.trigger_reason = TriggerReason.LOW_WHATSAPP_RATING
        job.scheduled_at = datetime.now(timezone.utc)
        await db.commit()
        return {"ok": True, "promoted": True}
    return {"ok": True, "promoted": False, "reason": "rating above threshold"}
