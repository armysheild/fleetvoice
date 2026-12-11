import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import cast, func, select, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import get_current_user
from ..database import get_db
from ..models import Bus, CallJob, CallReview, CallStatus, Operator, TriggerReason, Trip, User, UserRole
from ..schemas import CallJobOut, CallReviewOut, CallReviewPage, QueueStatusCounts, TestCallRequest
from ..redis_client import fixed_window_allow
from ..storage import presigned_url

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/calls", tags=["calls"])
IST = ZoneInfo("Asia/Kolkata")


def ist_day_start_utc(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=IST).astimezone(timezone.utc)


def apply_review_filters(q, bus_number, route, sentiment, issue_tag, search, date_from, date_to, dialect_name):
    if bus_number:
        q = q.where(Bus.bus_number.ilike(f"%{bus_number}%"))
    if route:
        q = q.where(Trip.route_name.ilike(f"%{route}%"))
    if sentiment:
        q = q.where(CallReview.sentiment == sentiment)
    if search:
        q = q.where(CallJob.passenger_name.ilike(f"%{search}%"))
    if issue_tag:
        q = q.where(issue_tag_filter(issue_tag, dialect_name))
    if date_from:
        q = q.where(CallReview.created_at >= ist_day_start_utc(date_from))
    if date_to:
        q = q.where(CallReview.created_at < ist_day_start_utc(date_to + timedelta(days=1)))
    return q


def issue_tag_filter(issue_tag: str, dialect_name: str):
    if dialect_name == "postgresql":
        return cast(CallReview.issue_tags, JSONB).contains([issue_tag])
    return cast(CallReview.issue_tags, String).like(f'%"{issue_tag}"%')


def _job_out(job: CallJob) -> CallJobOut:
    return CallJobOut(
        id=job.id, operator_id=job.operator_id, trip_id=job.trip_id,
        passenger_name=job.passenger_name, passenger_phone=job.passenger_phone,
        seat_number=job.seat_number, preferred_language=job.preferred_language,
        trigger_reason=job.trigger_reason.value, scheduled_at=job.scheduled_at,
        status=job.status.value, attempt_count=job.attempt_count,
        connected_seconds=job.connected_seconds, billed_seconds=job.billed_seconds,
        recording_s3_key=job.recording_s3_key, created_at=job.created_at,
    )


@router.get("", response_model=list[CallJobOut])
async def list_calls(
    status: Optional[str] = None,
    limit: int = Query(100, le=500),
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    q = (select(CallJob).where(CallJob.operator_id == user.operator_id)
         .order_by(CallJob.created_at.desc()).limit(limit).offset(offset))
    if status:
        q = q.where(CallJob.status == status)
    rows = (await db.execute(q)).scalars().all()
    return [_job_out(j) for j in rows]


@router.get("/queue-status", response_model=QueueStatusCounts)
async def queue_status(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(
        select(CallJob.status, func.count()).where(CallJob.operator_id == user.operator_id)
        .group_by(CallJob.status)
    )).all()
    counts = {s.value: 0 for s in CallStatus}
    for status, count in rows:
        counts[status.value if hasattr(status, "value") else str(status)] = count
    return QueueStatusCounts(counts=counts)


@router.get("/reviews", response_model=CallReviewPage)
async def list_reviews(
    bus_number: Optional[str] = None,
    route: Optional[str] = None,
    sentiment: Optional[str] = None,
    issue_tag: Optional[str] = None,
    search: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    dialect_name = db.bind.dialect.name
    q = (select(CallReview, CallJob, Trip, Bus)
         .join(CallJob, CallReview.call_job_id == CallJob.id)
         .join(Trip, CallJob.trip_id == Trip.id)
         .join(Bus, CallReview.bus_id == Bus.id)
         .where(CallReview.operator_id == user.operator_id))
    count_q = (select(func.count())
               .select_from(CallReview)
               .join(CallJob, CallReview.call_job_id == CallJob.id)
               .join(Trip, CallJob.trip_id == Trip.id)
               .join(Bus, CallReview.bus_id == Bus.id)
               .where(CallReview.operator_id == user.operator_id))
    q = apply_review_filters(q, bus_number, route, sentiment, issue_tag, search, date_from, date_to, dialect_name)
    count_q = apply_review_filters(count_q, bus_number, route, sentiment, issue_tag, search, date_from, date_to, dialect_name)
    total = (await db.execute(count_q)).scalar_one()
    rows = (await db.execute(q.order_by(CallReview.created_at.desc()).limit(limit).offset(offset))).all()

    out = []
    for review, job, trip, bus in rows:
        out.append(CallReviewOut(
            id=review.id, call_job_id=review.call_job_id, bus_id=review.bus_id,
            rating=review.rating, sentiment=review.sentiment.value,
            issue_tags=review.issue_tags or [], urgent_escalation=review.urgent_escalation,
            detected_language=review.detected_language, transcript=review.transcript or [],
            ai_summary=review.ai_summary, created_at=review.created_at,
            recording_url=presigned_url(job.recording_s3_key) if job.recording_s3_key else None,
            passenger_name=job.passenger_name, route_name=trip.route_name,
            bus_number=bus.bus_number, driver_name=trip.driver_name,
        ))
    return CallReviewPage(items=out, total=total, limit=limit, offset=offset)


@router.get("/{call_id}/audio-url")
async def audio_url(call_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await db.get(CallJob, call_id)
    if not job or job.operator_id != user.operator_id or not job.recording_s3_key:
        raise HTTPException(404, "recording not found")
    return {"url": presigned_url(job.recording_s3_key)}


@router.post("/test-call", response_model=CallJobOut)
async def test_call_now(payload: TestCallRequest,
                        user: User = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    """Trigger an immediate real outbound test call to a supervisor's phone."""
    if user.role == UserRole.VIEWER:
        raise HTTPException(403, "viewers cannot place test calls")
    if not await fixed_window_allow(f"test-call:{user.id}", limit=5, window_seconds=3600):
        raise HTTPException(429, "test call rate limit exceeded (5 per hour)")
    operator = await db.get(Operator, user.operator_id)
    if not operator:
        raise HTTPException(404, "operator not found")
    bus = (await db.execute(select(Bus).where(
        Bus.operator_id == operator.id, Bus.bus_number == payload.bus_number
    ))).scalars().first()
    if not bus:
        bus = Bus(operator_id=operator.id, bus_number=payload.bus_number, default_route=payload.route_name)
        db.add(bus)
        await db.flush()

    now = datetime.now(timezone.utc)
    trip = Trip(
        operator_id=operator.id, bus_id=bus.id, external_trip_code=None,
        route_name=payload.route_name, driver_name="Test Drive",
        scheduled_arrival=now, actual_arrival=now, delay_minutes=0,
    )
    db.add(trip)
    await db.flush()

    job = CallJob(
        operator_id=operator.id, trip_id=trip.id,
        passenger_name=payload.passenger_name, passenger_phone=payload.passenger_phone,
        trigger_reason=TriggerReason.MANUAL_TEST, scheduled_at=now, status=CallStatus.QUEUED,
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return _job_out(job)
