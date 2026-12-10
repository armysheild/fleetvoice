from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


# ---------- Ingestion ----------

class PassengerIn(BaseModel):
    passenger_name: str
    passenger_phone: str
    seat_number: Optional[str] = None
    preferred_language: str = "hi-IN"


class ManifestIngest(BaseModel):
    bus_number: str
    route_name: str
    driver_name: str
    conductor_name: Optional[str] = None
    external_trip_code: str = ""
    scheduled_arrival: datetime
    actual_arrival: datetime
    passengers: list[PassengerIn]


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
    passenger_name: str
    passenger_phone: str
    route_name: str
    bus_number: str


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

    model_config = {"from_attributes": True}


class OperatorUpdate(BaseModel):
    routing_mode: Optional[str] = None
    caller_id_pool: Optional[list[str]] = None
    max_cps: Optional[int] = None
    max_concurrency: Optional[int] = None
    monthly_minute_quota: Optional[int] = None
    escalation_webhook_url: Optional[str] = None
    escalation_phone: Optional[str] = None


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
