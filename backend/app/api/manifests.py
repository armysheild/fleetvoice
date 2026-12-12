import csv
import io
import logging
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import get_current_user
from ..database import get_db
from ..models import Bus, CallJob, CallStatus, Operator, RoutingMode, TriggerReason, Trip, User
from ..phone import normalize_phone
from ..redis_client import fixed_window_allow
from ..schemas import IngestResult, ManifestIngest
from ..workers.scheduler import IST, compute_scheduled_at, is_audit_sample
from ..workers.whatsapp import schedule_whatsapp_send, whatsapp_configured

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/manifests", tags=["manifests"])

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_CSV_ROWS = 5000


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
    return normalize_phone(phone)


async def ingest_manifest(db: AsyncSession, operator: Operator, data: ManifestIngest) -> IngestResult:
    sched = data.scheduled_arrival
    actual = data.actual_arrival
    for dt in (sched, actual):
        if dt.tzinfo is None:
            raise HTTPException(422, "arrival timestamps must include timezone info")
    delay = max(0, int((actual - sched).total_seconds() // 60))
    external_code = data.external_trip_code.strip() or None

    bus = await _get_or_create_bus(db, operator, data.bus_number.strip(), data.route_name.strip())

    # idempotent upsert: same external_trip_code updates the existing trip
    # (and reschedules its not-yet-dialed jobs) instead of duplicating it
    trip = None
    if external_code:
        trip = (await db.execute(select(Trip).where(
            Trip.operator_id == operator.id,
            Trip.external_trip_code == external_code,
        ))).scalars().first()
    else:
        # CSVs often lack an operator trip id. The operational identity is then
        # the same bus on the same route at the same scheduled arrival.
        trip = (await db.execute(select(Trip).where(
            Trip.operator_id == operator.id,
            Trip.bus_id == bus.id,
            Trip.route_name == data.route_name.strip(),
            Trip.scheduled_arrival == sched,
        ))).scalars().first()

    if trip:
        trip.bus_id = bus.id
        trip.route_name = data.route_name.strip()
        trip.driver_name = data.driver_name.strip()
        trip.conductor_name = data.conductor_name.strip() if data.conductor_name else None
        trip.scheduled_arrival = sched
        trip.actual_arrival = actual
        trip.delay_minutes = delay
    else:
        trip = Trip(
            operator_id=operator.id,
            bus_id=bus.id,
            external_trip_code=external_code,
            route_name=data.route_name.strip(),
            driver_name=data.driver_name.strip(),
            conductor_name=data.conductor_name.strip() if data.conductor_name else None,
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
    whatsapp_job_ids: list[str] = []
    use_whatsapp = operator.routing_mode == RoutingMode.HYBRID_WHATSAPP_FIRST and whatsapp_configured()
    for pax in data.passengers:
        phone = _normalize_phone(pax.passenger_phone)
        if phone in existing_phones:
            continue  # duplicate in payload or re-upload: passenger already has a job
        existing_phones.add(phone)
        scheduled_at = base_time + timedelta_seconds(jobs_created, operator.max_cps)
        if operator.routing_mode == RoutingMode.ALL_VOICE or not use_whatsapp:
            status = CallStatus.QUEUED
            trigger = TriggerReason.DELAYED_BUS if delay > 30 else TriggerReason.STANDARD_POST_TRIP
        else:
            # hybrid: WhatsApp first; voice only for delayed buses or audit sample.
            # If WhatsApp is not configured, use_whatsapp is false and calls remain voice-first.
            if delay > 30:
                status, trigger = CallStatus.QUEUED, TriggerReason.DELAYED_BUS
            elif is_audit_sample(operator.id, phone):
                status, trigger = CallStatus.QUEUED, TriggerReason.RANDOM_AUDIT
            else:
                status, trigger = CallStatus.WHATSAPP_SENT, TriggerReason.STANDARD_POST_TRIP

        job = CallJob(
            operator_id=operator.id,
            trip_id=trip.id,
            passenger_name=pax.passenger_name.strip(),
            passenger_phone=phone,
            seat_number=pax.seat_number.strip() if pax.seat_number else None,
            preferred_language=pax.preferred_language,
            trigger_reason=trigger,
            scheduled_at=scheduled_at,
            status=status,
        )
        db.add(job)
        await db.flush()
        if status == CallStatus.WHATSAPP_SENT:
            whatsapp_job_ids.append(job.id)
        jobs_created += 1

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "manifest conflicts with an existing trip/passenger; retry the upload")
    for job_id in whatsapp_job_ids:
        schedule_whatsapp_send(job_id)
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
    if not await fixed_window_allow(f"manifest-ingest:{user.operator_id}", limit=60, window_seconds=3600):
        raise HTTPException(429, "manifest ingest rate limit exceeded")
    operator = await db.get(Operator, user.operator_id)
    return await ingest_manifest(db, operator, payload)


def _parse_dt(raw: str) -> datetime:
    """Parse operational datetimes; naive values are India-local, never UTC.

    Date-only values are deliberately rejected: a trip arrival without a time
    would otherwise become midnight and schedule calls at the wrong time.
    """
    raw = " ".join((raw or "").strip().split())
    formats = (
        "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M%z",
        "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M%z",
        "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
        "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
        "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M",
        "%d/%m/%Y %I:%M:%S %p", "%d/%m/%Y %I:%M %p",
        "%d-%m-%Y %I:%M:%S %p", "%d-%m-%Y %I:%M %p",
    )
    dt = None
    for fmt in formats:
        try:
            dt = datetime.strptime(raw, fmt)
            break
        except ValueError:
            continue
    if dt is None:
        # Keep ISO fractional seconds and timezone offsets working, but do not
        # allow fromisoformat's date-only shorthand.
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{1,2}:\d{2}.*", raw):
            try:
                dt = datetime.fromisoformat(raw)
            except ValueError:
                pass
    if dt is None:
        raise HTTPException(
            422,
            f"unparseable timestamp {raw!r}; use YYYY-MM-DD HH:MM or DD/MM/YYYY HH:MM with an optional timezone",
        )
    if dt.tzinfo is None:
        # Fleet manifests are operational India-local times unless they
        # explicitly carry an offset.
        dt = dt.replace(tzinfo=IST)
    return dt


def _clean_row(row: dict) -> dict:
    clean = {}
    for key, value in row.items():
        if key is None:
            continue  # extra malformed tail columns are ignored after row validation
        if isinstance(value, list):
            value = ",".join(v or "" for v in value)
        clean[key.strip()] = (value or "").strip()
    return clean


@router.post("/upload-csv")
async def upload_csv(file: UploadFile,
                     user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    """Upload one CSV for the day; rows group into trips by bus/trip code."""
    if not await fixed_window_allow(f"manifest-csv:{user.operator_id}", limit=30, window_seconds=3600):
        raise HTTPException(429, "CSV upload rate limit exceeded")
    operator = await db.get(Operator, user.operator_id)
    raw = await file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise HTTPException(413, "CSV is too large (maximum 2 MB)")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(422, "CSV must be UTF-8 encoded")
    reader = csv.DictReader(io.StringIO(content))
    rows = [_clean_row(r) for r in list(reader)]
    if not rows:
        raise HTTPException(422, "CSV is empty")
    if len(rows) > MAX_CSV_ROWS:
        raise HTTPException(413, f"CSV has too many rows (maximum {MAX_CSV_ROWS})")

    required = {"bus_number", "route_name", "driver_name", "scheduled_arrival",
                "actual_arrival", "passenger_name", "passenger_phone"}
    missing = required - {k.strip() for k in (reader.fieldnames or [])}
    if missing:
        raise HTTPException(422, f"missing CSV columns: {sorted(missing)}")

    from ..schemas import PassengerIn
    groups: dict[tuple, list] = {}
    for row_number, r in enumerate(rows, start=2):
        if not any(r.values()):
            continue  # tolerate accidental fully blank spreadsheet rows
        missing_values = sorted(k for k in required if not r.get(k))
        if missing_values:
            raise HTTPException(422, f"row {row_number} missing values: {missing_values}")
        try:
            scheduled_arrival = _parse_dt(r["scheduled_arrival"])
            actual_arrival = _parse_dt(r["actual_arrival"])
        except HTTPException as exc:
            raise HTTPException(422, f"row {row_number}: {exc.detail}") from exc
        bus = r["bus_number"].strip()
        code = (r.get("external_trip_code") or "").strip()
        arrival_key = scheduled_arrival.astimezone(timezone.utc).isoformat()
        key = (bus, code) if code else (bus, r["route_name"].strip(), arrival_key)
        groups.setdefault(key, []).append((row_number, r, scheduled_arrival, actual_arrival))

    if not groups:
        raise HTTPException(422, "CSV has no valid passenger rows")

    payloads = []
    for group_rows in groups.values():
        first_row_number, first, first_scheduled, first_actual = group_rows[0]
        canonical = {
            field: (first.get(field) or "").strip()
            for field in ("bus_number", "route_name", "driver_name", "conductor_name", "external_trip_code")
        }
        for row_number, r, scheduled_arrival, actual_arrival in group_rows[1:]:
            mismatches = [
                field for field, expected in canonical.items()
                if (r.get(field) or "").strip() != expected
            ]
            if scheduled_arrival != first_scheduled:
                mismatches.append("scheduled_arrival")
            if actual_arrival != first_actual:
                mismatches.append("actual_arrival")
            if mismatches:
                raise HTTPException(
                    422,
                    f"row {row_number} conflicts with row {first_row_number} in the same trip; inconsistent fields: {sorted(set(mismatches))}",
                )

        passengers = []
        for row_number, r, _, _ in group_rows:
            try:
                passengers.append(PassengerIn(
                    passenger_name=r["passenger_name"].strip(),
                    passenger_phone=r["passenger_phone"].strip(),
                    seat_number=(r.get("seat_number") or "").strip() or None,
                    preferred_language=(r.get("preferred_language") or "auto").strip() or "auto",
                ))
            except ValidationError as e:
                raise HTTPException(422, f"invalid CSV data near row {row_number}: {e.errors()[0].get('msg')}") from e
        try:
            payload = ManifestIngest(
                bus_number=first["bus_number"].strip(),
                route_name=first["route_name"].strip(),
                driver_name=first["driver_name"].strip(),
                conductor_name=(first.get("conductor_name") or "").strip() or None,
                external_trip_code=(first.get("external_trip_code") or "").strip(),
                scheduled_arrival=first_scheduled,
                actual_arrival=first_actual,
                passengers=passengers,
            )
        except ValidationError as e:
            raise HTTPException(422, f"invalid CSV data near row {first_row_number}: {e.errors()[0].get('msg')}") from e
        payloads.append(payload)

    results = []
    for payload in payloads:
        results.append(await ingest_manifest(db, operator, payload))

    return {
        "trips_created": len(results),
        "total_jobs_created": sum(r.jobs_created for r in results),
        "trips": [r.model_dump() for r in results],
    }
