"""Post-call structured extraction and urgent escalation.

Runs Gemini structured output over the saved transcript, persists a
CallReview, and fires the operator escalation webhook for urgent cases.
"""
import asyncio
import json
import logging

import httpx

from ..config import settings
from ..database import SessionLocal
from ..models import Bus, CallJob, CallReview, Operator, Sentiment, Trip
from ..redis_client import load_transcript, release_call_slot
from ..schemas import ExtractedReview
from ..storage import presigned_url

log = logging.getLogger(__name__)

URGENT_TAGS = {"LOST_LUGGAGE", "RASH_DRIVING"}

EXTRACTION_PROMPT = """You are analyzing a post-journey feedback call transcript for an Indian intercity bus operator.
The transcript is between an AI feedback agent and a passenger, in Hindi/Marathi/English/Hinglish.

Extract structured feedback. Rating guidance:
- 5: excellent/bahut accha/bahut badhiya, no complaints
- 4: good/accha, minor praise, no real complaints
- 3: average/theek tha/okay, mixed feelings or mild complaints
- 2: bad/kharab, clear complaints
- 1: terrible/bahut kharab, severe complaints, anger, safety issues

Set urgent_escalation=true if: lost luggage, rash/dangerous driving, any safety threat, harassment, or rating is 1.
issue_tags must come only from the allowed enum. Use NONE only if the passenger raised no issues.

Transcript:
{transcript}
"""


def _format_transcript(transcript: list[dict]) -> str:
    lines = []
    for turn in transcript:
        speaker = "Agent" if turn["speaker"] == "agent" else "Passenger"
        lines.append(f"{speaker}: {turn['text']}")
    return "\n".join(lines)


async def extract_with_gemini(transcript: list[dict], client_factory=None) -> ExtractedReview:
    """Run structured extraction. Injectable client factory for tests."""
    if client_factory is None:
        def client_factory():
            from google import genai  # lazy import
            return genai.Client(api_key=settings.gemini_api_key,
                                http_options={"api_version": "v1beta"})

    client = client_factory()
    prompt = EXTRACTION_PROMPT.format(transcript=_format_transcript(transcript))
    schema = ExtractedReview.model_json_schema()

    response = await client.aio.models.generate_content(
        model=settings.gemini_model,
        contents=prompt,
        config={
            "response_mime_type": "application/json",
            "response_schema": schema,
            "temperature": 0.1,
        },
    )
    data = json.loads(response.text)
    return ExtractedReview.model_validate(data)


def apply_extraction_heuristics(review: ExtractedReview) -> ExtractedReview:
    """Deterministic safety net on top of the LLM judgment."""
    if review.rating == 1 or URGENT_TAGS.intersection(review.issue_tags):
        review.urgent_escalation = True
    if review.urgent_escalation and review.sentiment not in ("URGENT", "NEGATIVE"):
        review.sentiment = "URGENT"
    return review


async def run_extraction(call_job_id: str, client_factory=None) -> bool:
    """Extract, persist review, escalate if urgent. Idempotent. Returns True if a review was written."""
    transcript = await load_transcript(call_job_id)
    if not transcript:
        log.warning("no transcript found for job %s; skipping extraction", call_job_id)
        await release_call_slot_safe(call_job_id)
        return False

    async with SessionLocal() as db:
        job = await db.get(CallJob, call_job_id)
        if not job:
            return False
        from sqlalchemy import select
        existing = (await db.execute(
            select(CallReview.id).where(CallReview.call_job_id == call_job_id)
        )).first()
        if existing:
            await release_call_slot_safe(call_job_id)
            return False

        try:
            extracted = await extract_with_gemini(transcript, client_factory)
        except Exception as e:
            log.error("extraction failed for job %s: %s", call_job_id, e)
            await release_call_slot_safe(call_job_id)
            return False

        extracted = apply_extraction_heuristics(extracted)
        trip = await db.get(Trip, job.trip_id)

        review = CallReview(
            call_job_id=job.id,
            operator_id=job.operator_id,
            bus_id=trip.bus_id,
            rating=extracted.rating,
            sentiment=Sentiment(extracted.sentiment),
            issue_tags=extracted.issue_tags,
            urgent_escalation=extracted.urgent_escalation,
            detected_language=extracted.detected_language,
            transcript=transcript,
            ai_summary=extracted.ai_summary,
        )
        db.add(review)
        await db.commit()
        await db.refresh(review)
        log.info("review saved for job %s: rating=%s urgent=%s", call_job_id, review.rating, review.urgent_escalation)

    if extracted.urgent_escalation:
        await fire_escalation(job, trip, extracted, transcript)

    await release_call_slot_safe(call_job_id)
    return True


async def release_call_slot_safe(call_job_id: str):
    """Free the operator concurrency slot when the call is fully done."""
    async with SessionLocal() as db:
        job = await db.get(CallJob, call_job_id)
        if job:
            await release_call_slot(job.operator_id)


async def fire_escalation(job: CallJob, trip: Trip | None, extracted: ExtractedReview,
                          transcript: list[dict]):
    """POST an urgent escalation payload to the operator webhook."""
    async with SessionLocal() as db:
        operator = await db.get(Operator, job.operator_id)
        bus = await db.get(Bus, trip.bus_id) if trip else None
    if not operator or not operator.escalation_webhook_url:
        log.warning("urgent escalation for job %s but no webhook configured", job.id)
        return

    recording_url = presigned_url(job.recording_s3_key) if job.recording_s3_key else None
    payload = {
        "event": "urgent_escalation",
        "passenger_name": job.passenger_name,
        "passenger_phone": job.passenger_phone,
        "bus_number": bus.bus_number if bus else None,
        "route_name": trip.route_name if trip else None,
        "driver_name": trip.driver_name if trip else None,
        "rating": extracted.rating,
        "issue_tags": extracted.issue_tags,
        "summary": extracted.ai_summary,
        "recording_url": recording_url,
        "call_job_id": job.id,
    }
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(operator.escalation_webhook_url, json=payload)
            log.info("escalation webhook for job %s -> %s", job.id, resp.status_code)
    except Exception as e:
        log.error("escalation webhook failed for job %s: %s", job.id, e)


async def extraction_loop(poll_seconds: float = 5.0, stop_event: asyncio.Event | None = None):
    """Backoff sweep: pick up COMPLETED jobs that have a transcript but no review
    (covers cases where the in-process trigger died with the worker)."""
    from sqlalchemy import select
    from ..models import CallStatus
    log.info("extraction loop started")
    while stop_event is None or not stop_event.is_set():
        try:
            async with SessionLocal() as db:
                rows = (await db.execute(
                    select(CallJob).where(CallJob.status == CallStatus.COMPLETED).limit(50)
                )).scalars().all()
                pending = []
                for job in rows:
                    has = (await db.execute(
                        select(CallReview.id).where(CallReview.call_job_id == job.id)
                    )).first()
                    if not has:
                        pending.append(job.id)
            for job_id in pending:
                await run_extraction(job_id)
        except Exception as e:
            log.error("extraction sweep failed: %s", e)
        await asyncio.sleep(poll_seconds)
