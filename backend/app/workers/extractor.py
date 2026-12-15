"""Post-call structured extraction and urgent escalation.

Runs Sarvam structured output over the saved transcript, persists a
CallReview, and fires signed/retried operator escalation notifications.
"""
import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone

import httpx
from sqlalchemy.exc import IntegrityError

from ..auth import JWT_SECRET
from ..config import settings
from ..database import SessionLocal
from ..models import (ISSUE_TAGS, Bus, CallJob, CallReview, Operator, Sentiment,
                      Trip)
from ..redis_client import (acquire_extraction_permit, clear_extraction_state,
                            get_redis, load_transcript, release_extraction_permit,
                            schedule_extraction_backoff)
from ..schemas import ExtractedReview
from ..storage import presigned_url

log = logging.getLogger(__name__)

URGENT_TAGS = {"LOST_LUGGAGE", "RASH_DRIVING"}

EXTRACTION_PROMPT = """You are analyzing a post-journey feedback call transcript for an Indian intercity bus operator.
The transcript is between an AI feedback agent and a passenger in one or more Indian languages, possibly code-mixed with English.

Extract structured feedback. Rating guidance:
- 5: excellent/bahut accha/bahut badhiya, no complaints
- 4: good/accha, minor praise, no real complaints
- 3: average/theek tha/okay, mixed feelings or mild complaints
- 2: bad/kharab, clear complaints
- 1: terrible/bahut kharab, severe complaints, anger, safety issues

Set urgent_escalation=true if: lost luggage, rash/dangerous driving, any safety threat, harassment, or rating is 1.
issue_tags must come only from the allowed enum. Use NONE only if the passenger raised no issues.
detected_language must be the passenger's actual BCP-47 Indian locale (for example hi-IN, mr-IN, en-IN, ta-IN, te-IN, bn-IN, gu-IN, kn-IN, or pa-IN); use hi-IN for Hindi/Hinglish.
Telephony STT can confuse service words with severe safety phrases. Treat RASH_DRIVING as confirmed only when the passenger clearly and coherently describes dangerous/rash driving or confirms it. If the passenger later corrects the transcript or says driving was good, trust the later explicit correction and do not keep RASH_DRIVING. An isolated one- or two-word severe phrase without context is uncertain evidence, especially when it answers an unrelated question such as cleanliness.
Bracketed transcript entries such as "[unclear noise or no audible answer]" are internal markers, not passenger feedback; ignore them completely when extracting facts. Use only claims explicitly supported by passenger speech. Never infer that AC, cleanliness, staff behavior, comfort, punctuality, or any other topic was satisfactory merely because the agent asked about it or replied politely. If the passenger did not answer a topic, omit that topic from ai_summary. Treat extremely short noise-like or uncertain replies cautiously; do not convert them into detailed positive claims.

Calibration examples:
- Passenger: "Bahut kharab! Driver rash driving kar raha tha, hum dar gaye." -> rating 1, sentiment URGENT, issue_tags [RASH_DRIVING], urgent_escalation true.
- Passenger: "Safar accha tha bas AC slow tha." -> rating 3, sentiment NEUTRAL, issue_tags [AC_COOLING], urgent_escalation false.
- Agent asks about AC/cleanliness but passenger gives no audible answer; later passenger says only that the bus was on time -> do not claim AC or cleanliness feedback in ai_summary.

Transcript:
{transcript}
"""


def _format_transcript(transcript: list[dict]) -> str:
    lines = []
    for turn in transcript:
        speaker = "Agent" if turn["speaker"] == "agent" else "Passenger"
        lines.append(f"{speaker}: {turn['text']}")
    return "\n".join(lines)


def normalize_detected_language(value: str) -> str:
    """Normalize loose LLM language labels to the BCP-47 locales used by analytics."""
    raw = (value or "").strip().lower().replace("_", "-")
    if raw in {"hi", "hi-in", "hindi", "hinglish", "hindlish"} or "hinglish" in raw:
        return "hi-IN"
    if raw in {"mr", "mr-in", "marathi"}:
        return "mr-IN"
    if raw in {"en", "en-in", "english"}:
        return "en-IN"
    if re.fullmatch(r"[a-z]{2}-[a-z]{2}", raw):
        return f"{raw[:2]}-{raw[3:].upper()}"
    if re.fullmatch(r"[a-z]{2}", raw):
        return f"{raw}-IN"
    return "hi-IN"


def extraction_response_schema() -> dict:
    # Sarvam strict output is more reliable with this flat schema than model_json_schema().
    return {
        "type": "object",
        "properties": {
            "rating": {"type": "integer", "minimum": 1, "maximum": 5},
            "sentiment": {"type": "string", "enum": [s.value for s in Sentiment]},
            "issue_tags": {"type": "array", "items": {"type": "string", "enum": ISSUE_TAGS}},
            "urgent_escalation": {"type": "boolean"},
            "detected_language": {"type": "string"},
            "ai_summary": {"type": "string"},
        },
        "required": ["rating", "sentiment", "issue_tags", "urgent_escalation", "detected_language", "ai_summary"],
        "additionalProperties": False,
    }


async def extract_with_sarvam(transcript: list[dict], client_factory=None) -> ExtractedReview:
    """Run structured extraction. Injectable HTTP client factory for tests."""
    from ..voice.sarvam_llm import complete_sarvam_json

    schema = extraction_response_schema()
    data = await complete_sarvam_json(
        EXTRACTION_PROMPT.format(transcript=_format_transcript(transcript)),
        {"name": "extracted_review", "schema": schema},
        client_factory=client_factory,
    )
    extracted = ExtractedReview.model_validate(data)
    extracted.detected_language = normalize_detected_language(extracted.detected_language)
    return extracted


def passenger_retracted_rash_driving(transcript: list[dict] | None) -> bool:
    """Detect an explicit later passenger clarification that driving was good."""
    if not transcript:
        return False
    passenger_texts = [str(t.get("text", "")) for t in transcript if t.get("speaker") == "passenger"]
    rash_index = None
    rash_re = re.compile(r"rash|rash driving|dangerous driving|रश\s*ड्राइव|रैश\s*ड्राइव", re.I)
    for i, text in enumerate(passenger_texts):
        if rash_re.search(text):
            rash_index = i
            break
    later_texts = passenger_texts[rash_index + 1:] if rash_index is not None else passenger_texts
    positive_patterns = [
        re.compile(r"ड्राइविंग\s+(अच्छा|अच्छी|ठीक|सही)"),
        re.compile(r"driving\s+(was\s+)?(achha|accha|achhi|theek|thik|sahi|good|fine)", re.I),
    ]
    for text in later_texts:
        for pattern in positive_patterns:
            match = pattern.search(text)
            if not match:
                continue
            # Do not treat "driving achhi nahi thi" as a positive correction.
            following = text[match.end():match.end() + 28].lower()
            if not re.search(r"nahi|nahin|नहीं|नही", following):
                return True
    return False


def _remove_false_rash_claims(summary: str) -> str:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", summary or "") if s.strip()]
    kept = [s for s in sentences if not re.search(r"rash|rushed|dangerous driving", s, re.I)]
    cleaned = " ".join(kept).strip()
    correction = ("The passenger later clarified that the driving was good, so an earlier unclear "
                  "driving transcription is not treated as a confirmed safety complaint.")
    return f"{cleaned} {correction}".strip() if cleaned else correction


def apply_extraction_heuristics(review: ExtractedReview, transcript: list[dict] | None = None) -> ExtractedReview:
    """Deterministic safety net on top of the LLM judgment."""
    if "RASH_DRIVING" in review.issue_tags and passenger_retracted_rash_driving(transcript):
        review.issue_tags = [tag for tag in review.issue_tags if tag != "RASH_DRIVING"]
        if not review.issue_tags:
            review.issue_tags = ["NONE"]
        if "LOST_LUGGAGE" not in review.issue_tags and review.rating != 1:
            review.urgent_escalation = False
        if review.sentiment == "URGENT":
            review.sentiment = "NEGATIVE" if review.rating <= 2 else "NEUTRAL"
        review.ai_summary = _remove_false_rash_claims(review.ai_summary)
    if review.rating == 1 or URGENT_TAGS.intersection(review.issue_tags):
        review.urgent_escalation = True
    if review.urgent_escalation and review.sentiment not in ("URGENT", "NEGATIVE"):
        review.sentiment = "URGENT"
    return review


async def run_extraction(call_job_id: str, client_factory=None) -> bool:
    """Extract with a distributed lock and vendor-failure backoff."""
    if not await acquire_extraction_permit(call_job_id):
        return False
    try:
        return await _run_extraction_locked(call_job_id, client_factory)
    finally:
        await release_extraction_permit(call_job_id)


async def _run_extraction_locked(call_job_id: str, client_factory=None) -> bool:
    """Extract, persist review, escalate if urgent. Idempotent. Returns True if a review was written."""
    transcript = await load_transcript(call_job_id)
    if not transcript:
        log.warning("no transcript found for job %s; skipping extraction", call_job_id)
        await schedule_extraction_backoff(call_job_id)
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
            return False

        try:
            extracted = await extract_with_sarvam(transcript, client_factory)
        except Exception as e:
            log.error("extraction failed for job %s: %s", call_job_id, e)
            await schedule_extraction_backoff(call_job_id)
            return False

        extracted = apply_extraction_heuristics(extracted, transcript)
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
        try:
            await db.commit()
        except IntegrityError:
            # Concurrent in-process trigger and backoff sweep may extract together;
            # the unique call_job_id constraint makes the write idempotent.
            await db.rollback()
            return False
        await db.refresh(review)
        await clear_extraction_state(call_job_id)
        log.info("review saved for job %s: rating=%s urgent=%s", call_job_id, review.rating, review.urgent_escalation)

    if extracted.urgent_escalation:
        await fire_escalation(job, trip, extracted, transcript)
    return True


def escalation_signing_secret(operator_id: str) -> str:
    """Per-tenant webhook signing secret derived from the stable platform JWT secret."""
    return hmac.new(JWT_SECRET.encode(), f"escalation:{operator_id}".encode(), hashlib.sha256).hexdigest()


def signed_body_and_headers(payload: dict, operator_id: str) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    timestamp = str(int(time.time()))
    signed = f"{timestamp}.".encode() + body
    signature = hmac.new(escalation_signing_secret(operator_id).encode(), signed, hashlib.sha256).hexdigest()
    return body, {
        "Content-Type": "application/json",
        "X-FleetVoice-Timestamp": timestamp,
        "X-FleetVoice-Signature": signature,
    }


ESCALATION_QUEUE_KEY = "escalation_retry_queue"


async def enqueue_escalation_retry(operator_id: str, payload: dict, attempt: int = 1):
    """Persist a failed urgent notification in Redis for delayed worker retries."""
    delay = min(3600, 60 * (5 ** min(attempt - 1, 3)))
    item = {
        "id": uuid.uuid4().hex,
        "operator_id": operator_id,
        "payload": payload,
        "attempt": attempt,
    }
    await get_redis().zadd(
        ESCALATION_QUEUE_KEY,
        {json.dumps(item, separators=(",", ":")): time.time() + delay},
    )


async def process_due_escalation_retries(limit: int = 20) -> int:
    """Deliver due persisted escalation retries; successful removals are atomic enough
    for a single/multi-worker fleet because only the worker that zrem's the member owns it."""
    r = get_redis()
    rows = await r.zrangebyscore(ESCALATION_QUEUE_KEY, 0, time.time(), start=0, num=limit)
    processed = 0
    for raw in rows:
        if await r.zrem(ESCALATION_QUEUE_KEY, raw) != 1:
            continue  # another worker owns this retry
        try:
            item = json.loads(raw)
        except json.JSONDecodeError:
            continue
        async with SessionLocal() as db:
            operator = await db.get(Operator, item.get("operator_id", ""))
        if not operator or not operator.escalation_webhook_url:
            continue
        processed += 1
        delivered = await _post_escalation_webhook(operator, item["payload"], attempts=1)
        if not delivered and item.get("attempt", 1) < 5:
            await enqueue_escalation_retry(operator.id, item["payload"], item.get("attempt", 1) + 1)
        elif not delivered:
            log.error("escalation webhook permanently failed for operator %s", operator.id)
    return processed


async def _post_escalation_webhook(operator: Operator, payload: dict, attempts: int = 3) -> bool:
    if not operator.escalation_webhook_url:
        return False
    body, headers = signed_body_and_headers(payload, operator.id)
    async with httpx.AsyncClient(timeout=10) as client:
        for attempt in range(attempts):
            try:
                resp = await client.post(operator.escalation_webhook_url, content=body, headers=headers)
                if 200 <= resp.status_code < 300:
                    log.info("escalation webhook delivered for operator %s", operator.id)
                    return True
                log.warning("escalation webhook attempt %s got HTTP %s", attempt + 1, resp.status_code)
            except Exception as e:
                log.warning("escalation webhook attempt %s failed: %s", attempt + 1, e)
            if attempt < attempts - 1:
                await asyncio.sleep(2 ** attempt)
    log.error("escalation webhook delivery failed for operator %s", operator.id)
    return False


async def _send_escalation_sms(operator: Operator, payload: dict) -> bool:
    """Use the configured escalation phone as a Plivo SMS backup notification."""
    if not operator.escalation_phone or not operator.caller_id_pool:
        return False
    if not (settings.plivo_auth_id and settings.plivo_auth_token):
        return False
    text = (f"URGENT FleetVoice escalation: {payload['passenger_name']} rated "
            f"{payload['rating']}/5 on {payload.get('route_name') or 'trip'}. "
            f"Issues: {', '.join(payload.get('issue_tags') or [])}. Summary: {payload.get('summary', '')[:220]}")
    url = f"{settings.plivo_api_base}/Account/{settings.plivo_auth_id}/Message/"
    try:
        async with httpx.AsyncClient(auth=(settings.plivo_auth_id, settings.plivo_auth_token), timeout=10) as client:
            resp = await client.post(url, json={
                "src": operator.caller_id_pool[0],
                "dst": operator.escalation_phone,
                "text": text,
            })
        if resp.status_code < 400:
            log.info("escalation SMS sent for operator %s", operator.id)
            return True
        log.error("escalation SMS failed with HTTP %s", resp.status_code)
    except Exception as e:
        log.error("escalation SMS failed: %s", e)
    return False


async def fire_escalation(job: CallJob, trip: Trip | None, extracted: ExtractedReview,
                          transcript: list[dict]):
    """POST a signed urgent escalation payload and send SMS backup when configured."""
    async with SessionLocal() as db:
        operator = await db.get(Operator, job.operator_id)
        bus = await db.get(Bus, trip.bus_id) if trip else None
    if not operator or not (operator.escalation_webhook_url or operator.escalation_phone):
        log.warning("urgent escalation for job %s but no escalation channel configured", job.id)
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
        "operator_id": operator.id,
    }
    delivered = await _post_escalation_webhook(operator, payload)
    if not delivered and operator.escalation_webhook_url:
        await enqueue_escalation_retry(operator.id, payload)
    await _send_escalation_sms(operator, payload)


async def extraction_loop(poll_seconds: float = 5.0, stop_event: asyncio.Event | None = None):
    """Backoff sweep: pick up COMPLETED jobs that have a transcript but no review
    (covers cases where the in-process trigger died with the worker)."""
    from sqlalchemy import select
    from ..models import CallStatus
    log.info("extraction loop started")
    while stop_event is None or not stop_event.is_set():
        try:
            await process_due_escalation_retries()
            async with SessionLocal() as db:
                has_review = select(CallReview.id).where(CallReview.call_job_id == CallJob.id).exists()
                rows = (await db.execute(
                    select(CallJob).where(
                        CallJob.status == CallStatus.COMPLETED,
                        ~has_review,
                    ).order_by(CallJob.updated_at).limit(50)
                )).scalars().all()
                pending = [job.id for job in rows]
            for job_id in pending:
                await run_extraction(job_id)
        except Exception as e:
            log.error("extraction sweep failed: %s", e)
        await asyncio.sleep(poll_seconds)
