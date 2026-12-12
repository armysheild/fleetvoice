from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


# ---------- Ingestion ----------

class PassengerIn(BaseModel):
    passenger_name: str = Field(min_length=1, max_length=200)
    passenger_phone: str = Field(min_length=8, max_length=20)
    seat_number: Optional[str] = Field(default=None, max_length=10)
    preferred_language: str = Field(default="auto", pattern=r"^(auto|[a-z]{2,3}-[A-Z]{2})$", max_length=10)

    @field_validator("passenger_phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        from .phone import normalize_phone
        return normalize_phone(value)


class ManifestIngest(BaseModel):
    bus_number: str = Field(min_length=1, max_length=30)
    route_name: str = Field(min_length=1, max_length=200)
    driver_name: str = Field(min_length=1, max_length=200)
    conductor_name: Optional[str] = Field(default=None, max_length=200)
    external_trip_code: str = Field(default="", max_length=100)
    scheduled_arrival: datetime
    actual_arrival: datetime
    passengers: list[PassengerIn] = Field(min_length=1, max_length=500)


class IngestResult(BaseModel):
    trip_id: str
    jobs_created: int
    delay_minutes: int


# ---------- Calls ----------

class CallJobOut(BaseModel):
    id: str
    operator_id: str
    trip_id: str
    passenger_name: str
    passenger_phone: str
    seat_number: Optional[str]
    preferred_language: str
    trigger_reason: str
    scheduled_at: datetime
    status: str
    attempt_count: int
    connected_seconds: int
    billed_seconds: int
    recording_s3_key: Optional[str]
    created_at: datetime

    model_config = {"from_attributes": True}


class TestCallRequest(BaseModel):
    passenger_name: str = Field(min_length=1, max_length=200)
    passenger_phone: str = Field(min_length=8, max_length=20)
    route_name: str = Field(min_length=1, max_length=200)
    bus_number: str = Field(min_length=1, max_length=30)

    @field_validator("passenger_phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        from .phone import normalize_phone
        return normalize_phone(value)


class CallReviewOut(BaseModel):
    id: str
    call_job_id: str
    bus_id: str
    rating: int
    sentiment: str
    issue_tags: list[str]
    urgent_escalation: bool
    detected_language: str
    transcript: list[dict]
    ai_summary: str
    created_at: datetime
    recording_url: Optional[str] = None
    passenger_name: Optional[str] = None
    route_name: Optional[str] = None
    bus_number: Optional[str] = None
    driver_name: Optional[str] = None

    model_config = {"from_attributes": True}


class CallReviewPage(BaseModel):
    items: list[CallReviewOut]
    total: int
    limit: int
    offset: int


# ---------- Operators ----------

class OperatorOut(BaseModel):
    id: str
    name: str
    slug: str
    routing_mode: str
    caller_id_pool: list[str]
    max_cps: int
    max_concurrency: int
    monthly_minute_quota: int
    escalation_webhook_url: Optional[str]
    escalation_phone: Optional[str]
    escalation_webhook_secret: Optional[str] = None

    model_config = {"from_attributes": True}


class OperatorUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    routing_mode: Optional[str] = None
    caller_id_pool: Optional[list[str]] = Field(default=None, max_length=20)
    max_cps: Optional[int] = Field(default=None, ge=1, le=10)
    max_concurrency: Optional[int] = Field(default=None, ge=1, le=200)
    escalation_webhook_url: Optional[str] = Field(default=None, max_length=500)
    escalation_phone: Optional[str] = Field(default=None, max_length=20)

    @field_validator("caller_id_pool")
    @classmethod
    def _caller_ids(cls, value):
        if value is None:
            return value
        from .phone import normalize_phone
        return [normalize_phone(v) for v in value]

    @field_validator("escalation_phone")
    @classmethod
    def _escalation_phone(cls, value):
        if value in (None, ""):
            return None
        from .phone import normalize_phone
        return normalize_phone(value)

    @field_validator("escalation_webhook_url")
    @classmethod
    def _webhook(cls, value):
        from .validation import validate_webhook_url
        return validate_webhook_url(value)


# ---------- LLM extraction schema ----------

class ExtractedReview(BaseModel):
    rating: int = Field(ge=1, le=5, description="Overall passenger rating 1-5. 'theek tha'/average=3, good/accha=4, excellent/bahut accha=5, bad/kharab=2, terrible/very bad=1")
    sentiment: Literal["POSITIVE", "NEUTRAL", "NEGATIVE", "URGENT"]
    issue_tags: list[Literal[
        "AC_COOLING", "CLEANLINESS", "RASH_DRIVING", "STAFF_BEHAVIOR",
        "LATE_ARRIVAL", "LOST_LUGGAGE", "OVERCHARGING", "BOARDING_ISSUE", "NONE"
    ]]
    urgent_escalation: bool
    detected_language: str = Field(description="BCP-47 code e.g. hi-IN, mr-IN, en-IN")
    ai_summary: str = Field(description="2-3 sentence English summary of the passenger feedback")


# ---------- Analytics ----------

class OverviewMetrics(BaseModel):
    total_calls_dialed: int
    pickup_rate_pct: float
    avg_fleet_rating: float
    connected_minutes_used: float
    monthly_minute_quota: int
    estimated_cost_inr: float
    urgent_escalations: int
    reviews_count: int


class DailyTrendPoint(BaseModel):
    date: str
    avg_rating: float
    positive: int
    neutral: int
    negative: int
    urgent: int


class IssueTagCount(BaseModel):
    tag: str
    count: int


class BusLeaderboardRow(BaseModel):
    bus_id: str
    bus_number: str
    bus_type: str
    driver_name: str
    avg_rating: float
    reviews_count: int
    negative_count: int
    top_issue_tags: list[str]


class QueueStatusCounts(BaseModel):
    counts: dict[str, int]
