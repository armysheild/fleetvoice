import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_db
from ..models import CallJob
from ..plivo_security import plivo_ws_url, verify_plivo_http_request
from ..redis_client import get_redis
from ..workers.call_lifecycle import apply_call_outcome, parse_int, release_call_resources

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


async def _request_params(request: Request) -> dict:
    if request.method != "POST":
        return {}
    try:
        return dict(await request.form())
    except Exception:
        return {}


@router.api_route("/plivo/answer", methods=["GET", "POST"])
async def plivo_answer(request: Request, call_job_id: str):
    """Plivo answer URL: instruct the call to open a bidirectional audio stream."""
    params = await _request_params(request)
    if not verify_plivo_http_request(request, params):
        raise HTTPException(403, "invalid plivo signature")
    stream_ticket = secrets.token_urlsafe(32)
    await get_redis().set(f"plivo-stream-ticket:{stream_ticket}", call_job_id, ex=180)
    ws_url = f"{plivo_ws_url(call_job_id)}?stream_token={stream_ticket}"
    status_url = (
        f"{settings.public_base_url.rstrip('/')}/api/v1/webhooks/plivo/stream-status"
        f"?call_job_id={call_job_id}"
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f'<Stream bidirectional="true" keepCallAlive="true" statusCallbackUrl="{status_url}" '
        f'statusCallbackMethod="POST" contentType="audio/x-l16;rate=8000">{ws_url}</Stream>'
        "</Response>"
    )
    return Response(content=xml, media_type="application/xml")


@router.api_route("/plivo/hangup", methods=["GET", "POST"])
async def plivo_hangup(request: Request, call_job_id: str, db: AsyncSession = Depends(get_db)):
    """Plivo hangup callback: update final status and retry/finalize exactly once."""
    params = await _request_params(request)
    if not verify_plivo_http_request(request, params):
        raise HTTPException(403, "invalid plivo signature")
    form = params if request.method == "POST" else dict(request.query_params)
    log.info("hangup callback for job %s: %s", call_job_id, {k: v for k, v in form.items() if k in ("CallStatus", "Duration", "BillDuration", "HangupCause")})

    job = await db.get(CallJob, call_job_id)
    if not job:
        return {"ok": False}

    changed = apply_call_outcome(
        job,
        duration_seconds=parse_int(form.get("Duration")),
        billed_duration_seconds=parse_int(form.get("BillDuration")),
        hangup_cause=form.get("HangupCause") or form.get("CallStatus") or "",
        call_uuid=form.get("CallUUID") or form.get("CallUuid") or form.get("call_uuid"),
    )
    if changed:
        await db.commit()
        await release_call_resources(job)
    return {"ok": True}


@router.api_route("/plivo/stream-status", methods=["GET", "POST"])
async def plivo_stream_status(request: Request, call_job_id: str):
    """Plivo stream lifecycle callback; surfaced for production debugging."""
    params = await _request_params(request)
    if not verify_plivo_http_request(request, params):
        raise HTTPException(403, "invalid plivo signature")
    data = params if request.method == "POST" else dict(request.query_params)
    log.info(
        "stream status for job %s: event=%s reason=%s duration=%s stream=%s",
        call_job_id, data.get("Event"), data.get("StatusReason"),
        data.get("Duration"), data.get("StreamID"),
    )
    return {"ok": True}


# WhatsApp endpoints are added below; keeping them under the same webhook router
# preserves one public integration surface for operators.
from . import whatsapp_webhook as _whatsapp_webhook  # noqa: E402

router.include_router(_whatsapp_webhook.router)
