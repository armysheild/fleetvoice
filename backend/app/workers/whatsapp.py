"""Outbound WhatsApp feedback requests through the Meta WhatsApp Cloud API."""
import asyncio
import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy import select

from ..config import settings
from ..database import SessionLocal
from ..models import Bus, CallJob, CallStatus, Operator, Trip

log = logging.getLogger(__name__)
_background_tasks: set[asyncio.Task] = set()


def whatsapp_configured() -> bool:
    return bool(settings.whatsapp_access_token and settings.whatsapp_phone_number_id)


def schedule_whatsapp_send(call_job_id: str):
    task = asyncio.create_task(send_feedback_request(call_job_id))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def send_feedback_request(call_job_id: str) -> bool:
    """Send the approved feedback template. On failure, fall back to voice safely."""
    if not whatsapp_configured():
        return False
    async with SessionLocal() as db:
        job = await db.get(CallJob, call_job_id)
        if not job or job.status != CallStatus.WHATSAPP_SENT:
            return False
        operator = await db.get(Operator, job.operator_id)
        trip = await db.get(Trip, job.trip_id)
        bus = await db.get(Bus, trip.bus_id) if trip else None
        if not operator or not trip:
            return False

        api_version = settings.whatsapp_graph_api_version
        url = f"https://graph.facebook.com/{api_version}/{settings.whatsapp_phone_number_id}/messages"
        body = {
            "messaging_product": "whatsapp",
            "to": job.passenger_phone.lstrip("+"),
            "type": "template",
            "template": {
                "name": settings.whatsapp_template_name,
                "language": {"code": settings.whatsapp_template_language},
                "components": [{
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": job.passenger_name.split()[0]},
                        {"type": "text", "text": operator.name},
                        {"type": "text", "text": trip.route_name},
                        {"type": "text", "text": bus.bus_number if bus else ""},
                    ],
                }],
            },
        }
        headers = {"Authorization": f"Bearer {settings.whatsapp_access_token}"}
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.post(url, json=body, headers=headers)
            if resp.status_code < 400:
                log.info("whatsapp feedback request sent for job %s", job.id)
                return True
            log.error("whatsapp send failed for job %s: HTTP %s", job.id, resp.status_code)
        except Exception as e:
            log.error("whatsapp send failed for job %s: %s", job.id, e)

        # Fail closed into the voice path rather than silently losing feedback.
        job.status = CallStatus.QUEUED
        job.scheduled_at = datetime.now(timezone.utc)
        job.updated_at = datetime.now(timezone.utc)
        await db.commit()
        return False
