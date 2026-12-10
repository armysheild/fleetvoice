import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_db
from ..models import CallJob
from ..plivo_security import plivo_ws_url, verify_plivo_http_request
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
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f'<Stream bidirectional="true" keepCallAlive="false" '
        f'contentType="audio/x-mulaw;rate=8000">{plivo_ws_url(call_job_id)}</Stream>'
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


# WhatsApp endpoints are added below; keeping them under the same webhook router
# preserves one public integration surface for operators.
from . import whatsapp_webhook as _whatsapp_webhook  # noqa: E402

router.include_router(_whatsapp_webhook.router)
