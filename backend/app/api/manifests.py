import csv
import io
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import get_current_user
from ..database import get_db
from ..models import Bus, CallJob, CallStatus, Operator, RoutingMode, TriggerReason, Trip, User
from ..schemas import IngestResult, ManifestIngest
from ..workers.scheduler import compute_scheduled_at, is_audit_sample

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/manifests", tags=["manifests"])


async def _get_operator(db: AsyncSession, operator_slug: str) -> Operator:
    op = (await db.execute(select(Operator).where(Operator.slug == operator_slug))).scalars().first()
    if not op:
        raise HTTPException(404, f"operator {operator_slug!r} not found")
    return op


async def _get_or_create_bus(db: AsyncSession, operator: Operator, bus_number: str, route_name: str) -> Bus:
    bus = (await db.execute(select(Bus).where(
        Bus.operator_id == operator.id, Bus.bus_number == bus_number
    ))).scalars().first()
    if not bus:
        bus = Bus(operator_id=operator.id, bus_number=bus_number, default_route=route_name)
        db.add(bus)
        await db.flush()
    return bus


def _normalize_phone(phone: str) -> str:
    digits = "".join(c for c in phone if c.isdigit() or c == "+")
    if digits.startswith("+"):
        return digits
    if digits.startswith("91") and len(digits) == 12:
        return f"+{digits}"
    if len(digits) == 10:
        return f"+91{digits}"
    return f"+{digits}"


async def ingest_manifest(db: AsyncSession, operator: Operator, data: ManifestIngest) -> IngestResult:
    sched = data.scheduled_arrival
    actual = data.actual_arrival
    for dt in (sched, actual):
        if dt.tzinfo is None:
            raise HTTPException(422, "arrival timestamps must include timezone info")
    delay = max(0, int((actual - sched).total_seconds() // 60))

    bus = await _get_or_create_bus(db, operator, data.bus_number, data.route_name)

    # idempotent upsert: same external_trip_code updates the existing trip
    # (and reschedules its not-yet-dialed jobs) instead of duplicating it
    trip = None
    if data.external_trip_code:
        trip = (await db.execute(select(Trip).where(
            Trip.operator_id == operator.id,
            Trip.external_trip_code == data.external_trip_code,
        ))).scalars().first()

    if trip:
        trip.bus_id = bus.id
        trip.route_name = data.route_name
        trip.driver_name = data.driver_name
        trip.conductor_name = data.conductor_name
        trip.scheduled_arrival = sched
        trip.actual_arrival = actual
        trip.delay_minutes = delay
    else:
        trip = Trip(
            operator_id=operator.id,
            bus_id=bus.id,
            external_trip_code=data.external_trip_code,
            route_name=data.route_name,
            driver_name=data.driver_name,
            conductor_name=data.conductor_name,
            scheduled_arrival=sched,
            actual_arrival=actual,
            delay_minutes=delay,
        )
        db.add(trip)
        await db.flush()

    base_time = compute_scheduled_at(actual)

    # reschedule pending jobs that haven't been dialed yet
    pending = (await db.execute(select(CallJob).where(
        CallJob.trip_id == trip.id,
        CallJob.status.in_([CallStatus.QUEUED, CallStatus.WHATSAPP_SENT]),
        CallJob.plivo_call_uuid.is_(None),
    ))).scalars().all()
    for idx, job in enumerate(pending):
        job.scheduled_at = base_time + timedelta_seconds(idx, operator.max_cps)

    existing_phones = {j.passenger_phone for j in (await db.execute(
        select(CallJob).where(CallJob.trip_id == trip.id))).scalars().all()}

    jobs_created = 0
    for idx, pax in enumerate(data.passengers):
        if _normalize_phone(pax.passenger_phone) in existing_phones:
            continue  # re-upload: passenger already has a job on this trip
        scheduled_at = base_time + timedelta_seconds(idx, operator.max_cps)
        if operator.routing_mode == RoutingMode.ALL_VOICE:
            status = CallStatus.QUEUED
            trigger = TriggerReason.DELAYED_BUS if delay > 30 else TriggerReason.STANDARD_POST_TRIP
        else:
            # hybrid: WhatsApp first; voice only for delayed buses or audit sample
            if delay > 30:
                status, trigger = CallStatus.QUEUED, TriggerReason.DELAYED_BUS
            elif is_audit_sample(operator.id, pax.passenger_phone):
                status, trigger = CallStatus.QUEUED, TriggerReason.RANDOM_AUDIT
            else:
                status, trigger = CallStatus.WHATSAPP_SENT, TriggerReason.STANDARD_POST_TRIP

        job = CallJob(
            operator_id=operator.id,
            trip_id=trip.id,
            passenger_name=pax.passenger_name.strip(),
            passenger_phone=_normalize_phone(pax.passenger_phone),
            seat_number=pax.seat_number,
            preferred_language=pax.preferred_language,
            trigger_reason=trigger,
            scheduled_at=scheduled_at,
            status=status,
        )
        db.add(job)
        jobs_created += 1

    await db.commit()
    return IngestResult(trip_id=trip.id, jobs_created=jobs_created, delay_minutes=delay)


def timedelta_seconds(index: int, max_cps: int):
    """Pace passengers so calls don't burst: spread across seconds by CPS."""
    from datetime import timedelta
    cps = max(1, max_cps)
    return timedelta(seconds=index // cps)


@router.post("/ingest", response_model=IngestResult)
async def ingest_json(payload: ManifestIngest,
                      user: User = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)):
    operator = await db.get(Operator, user.operator_id)
    return await ingest_manifest(db, operator, payload)


def _parse_dt(raw: str) -> datetime:
    raw = raw.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(raw, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        raise HTTPException(422, f"unparseable timestamp: {raw!r}")


@router.post("/upload-csv")
async def upload_csv(file: UploadFile,
                     user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    """One CSV for the whole day's schedule — rows are grouped into trips by
    (bus_number, external_trip_code); when no trip code is given the fallback key is
    (bus_number, route_name, scheduled_arrival). Each row carries its own bus, route,
    and arrival times, so mixed fleets upload in a single file.
    Columns: bus_number,route_name,driver_name,conductor_name,external_trip_code,
    scheduled_arrival,actual_arrival,passenger_name,passenger_phone,seat_number,preferred_language"""
    operator = await db.get(Operator, user.operator_id)
    content = (await file.read()).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(content))
    rows = list(reader)
    if not rows:
        raise HTTPException(422, "CSV is empty")

    required = {"bus_number", "route_name", "driver_name", "scheduled_arrival",
                "actual_arrival", "passenger_name", "passenger_phone"}
    missing = required - {k.strip() for k in (reader.fieldnames or [])}
    if missing:
        raise HTTPException(422, f"missing CSV columns: {sorted(missing)}")

    from ..schemas import PassengerIn
    groups: dict[tuple, list] = {}
    for r in rows:
        if not (r.get("passenger_name") and r.get("passenger_phone")):
            continue
        bus = r["bus_number"].strip()
        code = (r.get("external_trip_code") or "").strip()
        key = (bus, code) if code else (bus, r["route_name"].strip(), r["scheduled_arrival"].strip())
        groups.setdefault(key, []).append(r)

    if not groups:
        raise HTTPException(422, "CSV has no valid passenger rows")

    results = []
    for group_rows in groups.values():
        first = group_rows[0]
        payload = ManifestIngest(
            bus_number=first["bus_number"].strip(),
            route_name=first["route_name"].strip(),
            driver_name=first["driver_name"].strip(),
            conductor_name=(first.get("conductor_name") or "").strip() or None,
            external_trip_code=(first.get("external_trip_code") or "").strip(),
            scheduled_arrival=_parse_dt(first["scheduled_arrival"]),
            actual_arrival=_parse_dt(first["actual_arrival"]),
            passengers=[
                PassengerIn(
                    passenger_name=r["passenger_name"].strip(),
                    passenger_phone=r["passenger_phone"].strip(),
                    seat_number=(r.get("seat_number") or "").strip() or None,
                    preferred_language=(r.get("preferred_language") or "hi-IN").strip() or "hi-IN",
                )
                for r in group_rows
            ],
        )
        results.append(await ingest_manifest(db, operator, payload))

    return {
        "trips_created": len(results),
        "total_jobs_created": sum(r.jobs_created for r in results),
        "trips": [r.model_dump() for r in results],
    }
