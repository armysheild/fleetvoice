from collections import Counter
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import get_current_user
from ..database import get_db
from ..models import (PLAN_PRICES_INR, STANDARD_VOICE_RATE_PER_MINUTE_INR, Bus,
                      CallJob, CallReview, CallStatus, Operator, Sentiment, Trip,
                      User)
from ..schemas import BusLeaderboardRow, DailyTrendPoint, IssueTagCount, OverviewMetrics
from ..workers.dialer import billed_seconds_total, minute_balance_seconds

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])

COST_PER_MINUTE_INR = STANDARD_VOICE_RATE_PER_MINUTE_INR


async def _operator(db: AsyncSession, user: User) -> Operator:
    return await db.get(Operator, user.operator_id)


@router.get("/overview", response_model=OverviewMetrics)
async def overview(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    operator = await _operator(db, user)
    oid = operator.id

    dialed = (await db.execute(select(func.count(CallJob.id)).where(
        CallJob.operator_id == oid,
        CallJob.status.in_([CallStatus.COMPLETED, CallStatus.SHORT_DROP, CallStatus.NO_ANSWER,
                            CallStatus.IN_PROGRESS, CallStatus.FAILED]),
    ))).scalar() or 0

    completed = (await db.execute(select(func.count(CallJob.id)).where(
        CallJob.operator_id == oid, CallJob.status == CallStatus.COMPLETED,
    ))).scalar() or 0

    avg_rating = (await db.execute(select(func.avg(CallReview.rating)).where(
        CallReview.operator_id == oid
    ))).scalar()

    billed = await billed_seconds_total(db, operator)
    minutes_used = round(billed / 60.0, 1)

    urgent = (await db.execute(select(func.count(CallReview.id)).where(
        CallReview.operator_id == oid, CallReview.urgent_escalation.is_(True)
    ))).scalar() or 0

    reviews_count = (await db.execute(select(func.count(CallReview.id)).where(
        CallReview.operator_id == oid
    ))).scalar() or 0

    return OverviewMetrics(
        total_calls_dialed=dialed,
        pickup_rate_pct=round(100.0 * completed / dialed, 1) if dialed else 0.0,
        avg_fleet_rating=round(float(avg_rating or 0), 2),
        connected_minutes_used=minutes_used,
        monthly_minute_quota=round(operator.minute_credit_seconds / 60),
        estimated_cost_inr=round(minutes_used * COST_PER_MINUTE_INR, 2),
        urgent_escalations=urgent,
        reviews_count=reviews_count,
    )


@router.get("/usage")
async def usage(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Lifetime minute consumption against prepaid minute credit."""
    operator = await _operator(db, user)
    now = datetime.now(timezone.utc)
    cycle_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    billed = await billed_seconds_total(db, operator)
    balance_seconds = await minute_balance_seconds(db, operator)
    minutes = round(billed / 60.0, 1)
    credit_minutes = round(operator.minute_credit_seconds / 60.0, 1)

    return {
        "plan_tier": operator.plan_tier.value,
        "plan_price_inr": PLAN_PRICES_INR[operator.plan_tier],
        "minutes_used": minutes,
        "monthly_minute_quota": credit_minutes,  # backwards-compatible field now means total prepaid credit
        "minute_credit_minutes": credit_minutes,
        "minute_balance_minutes": round(balance_seconds / 60.0, 1),
        "usage_pct": round(100.0 * minutes / credit_minutes, 1) if credit_minutes else 0.0,
        "minutes_remaining": round(balance_seconds / 60.0, 1),
        "estimated_cost_inr": round(minutes * COST_PER_MINUTE_INR, 2),
        "cycle_start": cycle_start.isoformat(),
        "plan_expires_at": None,
        "quota_exhausted": balance_seconds < 30,
    }


@router.get("/trends", response_model=list[DailyTrendPoint])
async def trends(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(
        select(CallReview).where(CallReview.operator_id == user.operator_id).order_by(CallReview.created_at)
    )).scalars().all()

    by_day: dict[str, list[CallReview]] = {}
    for r in rows:
        day = r.created_at.astimezone(timezone.utc).strftime("%Y-%m-%d")
        by_day.setdefault(day, []).append(r)

    out = []
    for day, reviews in sorted(by_day.items()):
        def count(s):
            return sum(1 for r in reviews if r.sentiment == s)
        out.append(DailyTrendPoint(
            date=day,
            avg_rating=round(sum(r.rating for r in reviews) / len(reviews), 2),
            positive=count(Sentiment.POSITIVE), neutral=count(Sentiment.NEUTRAL),
            negative=count(Sentiment.NEGATIVE), urgent=count(Sentiment.URGENT),
        ))
    return out


@router.get("/issue-tags", response_model=list[IssueTagCount])
async def issue_tags(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(
        select(CallReview.issue_tags).where(CallReview.operator_id == user.operator_id)
    )).scalars().all()
    counter: Counter = Counter()
    for tags in rows:
        for tag in tags or []:
            if tag != "NONE":
                counter[tag] += 1
    return [IssueTagCount(tag=tag, count=n) for tag, n in counter.most_common()]


@router.get("/fleet-leaderboard", response_model=list[BusLeaderboardRow])
async def fleet_leaderboard(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    buses = (await db.execute(select(Bus).where(Bus.operator_id == user.operator_id))).scalars().all()

    out = []
    for bus in buses:
        reviews = (await db.execute(
            select(CallReview).where(CallReview.bus_id == bus.id)
        )).scalars().all()
        if not reviews:
            continue
        latest_trip = (await db.execute(
            select(Trip).where(Trip.bus_id == bus.id).order_by(Trip.created_at.desc()).limit(1)
        )).scalars().first()
        counter: Counter = Counter()
        for r in reviews:
            for tag in r.issue_tags or []:
                if tag != "NONE":
                    counter[tag] += 1
        negative = sum(1 for r in reviews if r.sentiment in (Sentiment.NEGATIVE, Sentiment.URGENT))
        out.append(BusLeaderboardRow(
            bus_id=bus.id, bus_number=bus.bus_number, bus_type=bus.bus_type,
            driver_name=latest_trip.driver_name if latest_trip else "-",
            avg_rating=round(sum(r.rating for r in reviews) / len(reviews), 2),
            reviews_count=len(reviews), negative_count=negative,
            top_issue_tags=[t for t, _ in counter.most_common(3)],
        ))
    out.sort(key=lambda r: r.avg_rating)
    return out
