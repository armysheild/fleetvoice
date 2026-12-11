import enum
import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base

JSONType = sa.JSON().with_variant(JSONB(), "postgresql")


def utcnow():
    return datetime.now(timezone.utc)


def new_uuid():
    return str(uuid.uuid4())


class RoutingMode(str, enum.Enum):
    ALL_VOICE = "ALL_VOICE"
    HYBRID_WHATSAPP_FIRST = "HYBRID_WHATSAPP_FIRST"


class UserRole(str, enum.Enum):
    OWNER = "OWNER"
    SUPERVISOR = "SUPERVISOR"
    VIEWER = "VIEWER"


class PlanTier(str, enum.Enum):
    TRIAL = "TRIAL"          # 50 free trial minutes
    STARTER = "STARTER"      # 500 prepaid minutes
    GROWTH = "GROWTH"        # 2,500 prepaid minutes
    ENTERPRISE = "ENTERPRISE"  # 10,000 prepaid minutes


PLAN_QUOTAS = {
    PlanTier.TRIAL: 50,
    PlanTier.STARTER: 500,
    PlanTier.GROWTH: 2500,
    PlanTier.ENTERPRISE: 10000,
}

# Prepaid minute packs are deliberately priced at the public standard rate.
# Enterprise procurement can negotiate volume terms offline, but self-serve
# checkout never discounts below the sustainable rate floor.
PLAN_PRICES_INR = {
    PlanTier.TRIAL: 0,
    PlanTier.STARTER: 1600,
    PlanTier.GROWTH: 8000,
    PlanTier.ENTERPRISE: 32000,
}
STANDARD_VOICE_RATE_PER_MINUTE_INR = 3.20
MINIMUM_BILLABLE_SECONDS_PER_ANSWERED_CALL = 30


class TriggerReason(str, enum.Enum):
    STANDARD_POST_TRIP = "STANDARD_POST_TRIP"
    LOW_WHATSAPP_RATING = "LOW_WHATSAPP_RATING"
    DELAYED_BUS = "DELAYED_BUS"
    RANDOM_AUDIT = "RANDOM_AUDIT"
    MANUAL_TEST = "MANUAL_TEST"


class CallStatus(str, enum.Enum):
    QUEUED = "QUEUED"
    WHATSAPP_SENT = "WHATSAPP_SENT"
    DIALING = "DIALING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    NO_ANSWER = "NO_ANSWER"
    SHORT_DROP = "SHORT_DROP"
    FAILED = "FAILED"


class Sentiment(str, enum.Enum):
    POSITIVE = "POSITIVE"
    NEUTRAL = "NEUTRAL"
    NEGATIVE = "NEGATIVE"
    URGENT = "URGENT"


class PaymentStatus(str, enum.Enum):
    CREATED = "CREATED"
    CAPTURED = "CAPTURED"
    FAILED = "FAILED"


ISSUE_TAGS = [
    "AC_COOLING", "CLEANLINESS", "RASH_DRIVING", "STAFF_BEHAVIOR",
    "LATE_ARRIVAL", "LOST_LUGGAGE", "OVERCHARGING", "BOARDING_ISSUE", "NONE",
]

StrEnum = lambda e: sa.Enum(e, native_enum=False, length=64)  # noqa: E731


class Operator(Base):
    __tablename__ = "operators"

    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    slug: Mapped[str] = mapped_column(sa.String(100), unique=True, nullable=False, index=True)
    routing_mode: Mapped[RoutingMode] = mapped_column(StrEnum(RoutingMode), default=RoutingMode.ALL_VOICE)
    caller_id_pool: Mapped[list] = mapped_column(JSONType, default=list)
    max_cps: Mapped[int] = mapped_column(sa.Integer, default=3)
    max_concurrency: Mapped[int] = mapped_column(sa.Integer, default=50)
    monthly_minute_quota: Mapped[int] = mapped_column(sa.Integer, default=50)
    minute_credit_seconds: Mapped[int] = mapped_column(sa.Integer, default=3000)
    escalation_webhook_url: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    escalation_phone: Mapped[str | None] = mapped_column(sa.String(20), nullable=True)
    plan_tier: Mapped[PlanTier] = mapped_column(StrEnum(PlanTier), default=PlanTier.TRIAL)
    plan_expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    razorpay_customer_id: Mapped[str | None] = mapped_column(sa.String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=utcnow)

    buses: Mapped[list["Bus"]] = relationship(back_populates="operator")
    users: Mapped[list["User"]] = relationship(back_populates="operator")


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=new_uuid)
    operator_id: Mapped[str] = mapped_column(sa.ForeignKey("operators.id"), index=True)
    email: Mapped[str] = mapped_column(sa.String(200), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(sa.String(300), nullable=False)
    role: Mapped[UserRole] = mapped_column(StrEnum(UserRole), default=UserRole.OWNER)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=utcnow)

    operator: Mapped[Operator] = relationship(back_populates="users")


class Bus(Base):
    __tablename__ = "buses"

    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=new_uuid)
    operator_id: Mapped[str] = mapped_column(sa.ForeignKey("operators.id"), index=True)
    bus_number: Mapped[str] = mapped_column(sa.String(30), nullable=False, index=True)
    bus_type: Mapped[str] = mapped_column(sa.String(100), default="AC Sleeper 2x1")
    default_route: Mapped[str] = mapped_column(sa.String(200), default="")
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True)

    operator: Mapped[Operator] = relationship(back_populates="buses")

    __table_args__ = (sa.UniqueConstraint("operator_id", "bus_number", name="uq_bus_operator_number"),)


class Trip(Base):
    __tablename__ = "trips"

    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=new_uuid)
    operator_id: Mapped[str] = mapped_column(sa.ForeignKey("operators.id"), index=True)
    bus_id: Mapped[str] = mapped_column(sa.ForeignKey("buses.id"), index=True)
    external_trip_code: Mapped[str | None] = mapped_column(sa.String(100), nullable=True)
    route_name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    driver_name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    conductor_name: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)
    scheduled_arrival: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    actual_arrival: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    delay_minutes: Mapped[int] = mapped_column(sa.Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=utcnow)

    bus: Mapped[Bus] = relationship()

    __table_args__ = (
        sa.UniqueConstraint("operator_id", "external_trip_code", name="uq_trip_operator_external"),
    )


class CallJob(Base):
    __tablename__ = "call_jobs"

    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=new_uuid)
    operator_id: Mapped[str] = mapped_column(sa.ForeignKey("operators.id"), index=True)
    trip_id: Mapped[str] = mapped_column(sa.ForeignKey("trips.id"), index=True)
    passenger_name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    passenger_phone: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    seat_number: Mapped[str | None] = mapped_column(sa.String(10), nullable=True)
    preferred_language: Mapped[str] = mapped_column(sa.String(10), default="hi-IN")
    trigger_reason: Mapped[TriggerReason] = mapped_column(StrEnum(TriggerReason), default=TriggerReason.STANDARD_POST_TRIP)
    scheduled_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), index=True)
    status: Mapped[CallStatus] = mapped_column(StrEnum(CallStatus), default=CallStatus.QUEUED, index=True)
    attempt_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    caller_id_used: Mapped[str | None] = mapped_column(sa.String(20), nullable=True)
    media_stream_connected: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    plivo_call_uuid: Mapped[str | None] = mapped_column(sa.String(100), nullable=True, index=True)
    connected_seconds: Mapped[int] = mapped_column(sa.Integer, default=0)
    billed_seconds: Mapped[int] = mapped_column(sa.Integer, default=0)
    attempt_billed_seconds: Mapped[int] = mapped_column(sa.Integer, default=0)
    billed_call_amounts: Mapped[dict] = mapped_column(sa.JSON, default=dict)
    recording_s3_key: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    trip: Mapped[Trip] = relationship()
    review: Mapped["CallReview | None"] = relationship(back_populates="call_job", uselist=False)

    __table_args__ = (
        sa.Index("ix_call_jobs_poll", "status", "scheduled_at"),
        sa.UniqueConstraint("trip_id", "passenger_phone", name="uq_calljob_trip_passenger"),
    )


class CallReview(Base):
    __tablename__ = "call_reviews"

    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=new_uuid)
    call_job_id: Mapped[str] = mapped_column(sa.ForeignKey("call_jobs.id"), unique=True, index=True)
    operator_id: Mapped[str] = mapped_column(sa.ForeignKey("operators.id"), index=True)
    bus_id: Mapped[str] = mapped_column(sa.ForeignKey("buses.id"), index=True)
    rating: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    sentiment: Mapped[Sentiment] = mapped_column(StrEnum(Sentiment), nullable=False)
    issue_tags: Mapped[list] = mapped_column(JSONType, default=list)
    urgent_escalation: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    detected_language: Mapped[str] = mapped_column(sa.String(10), default="hi-IN")
    transcript: Mapped[list] = mapped_column(JSONType, default=list)
    ai_summary: Mapped[str] = mapped_column(sa.Text, default="")
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=utcnow)

    call_job: Mapped[CallJob] = relationship(back_populates="review")
    bus: Mapped[Bus] = relationship()

    __table_args__ = (
        sa.Index("ix_call_reviews_operator_created_at", "operator_id", "created_at"),
    )


class BillingPayment(Base):
    """Local idempotent record of a Razorpay order/payment lifecycle."""

    __tablename__ = "billing_payments"

    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=new_uuid)
    operator_id: Mapped[str] = mapped_column(sa.ForeignKey("operators.id"), index=True)
    order_id: Mapped[str] = mapped_column(sa.String(100), unique=True, nullable=False, index=True)
    payment_id: Mapped[str | None] = mapped_column(sa.String(100), unique=True, nullable=True, index=True)
    plan_tier: Mapped[PlanTier] = mapped_column(StrEnum(PlanTier), nullable=False)
    amount_paise: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    currency: Mapped[str] = mapped_column(sa.String(8), default="INR")
    status: Mapped[PaymentStatus] = mapped_column(StrEnum(PaymentStatus), default=PaymentStatus.CREATED)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    operator: Mapped[Operator] = relationship()
