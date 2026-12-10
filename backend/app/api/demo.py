"""Browser live-demo endpoint: runs the exact production conversation logic
(system prompt, turn structure, sentence chunking) through Gemini — the same
brain as real telephony calls. Speech transport happens in the browser via the
Web Speech API instead of Plivo/Sarvam.
"""
import logging

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth import get_current_user
from ..config import settings
from ..database import get_db
from ..models import User
from ..redis_client import fixed_window_allow
from ..voice.gemini_stream import build_system_prompt

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/demo", tags=["demo"])


class DemoTurn(BaseModel):
    speaker: Literal["passenger", "agent"]
    text: str = Field(min_length=1, max_length=2000)


class DemoChatRequest(BaseModel):
    passenger_name: str = Field(default="Demo Passenger", max_length=200)
    route_name: str = Field(default="Aurangabad to Pune", max_length=200)
    bus_number: str = Field(default="MH-20-BL-4512", max_length=30)
    driver_name: str = Field(default="Ramesh Pawar", max_length=200)
    language: str = Field(default="hi-IN", max_length=10)
    conversation: list[DemoTurn] = Field(max_length=30)


class DemoChatResponse(BaseModel):
    reply: str
    engine: str


def opening_greeting(passenger_name: str, route_name: str, bus_number: str, operator_name: str) -> str:
    return (
        f"Namaste {passenger_name}, this is an automated feedback call from {operator_name} "
        f"regarding your {route_name} journey on bus {bus_number}. How was your overall travel experience?"
    )


@router.post("/chat", response_model=DemoChatResponse)
async def demo_chat(payload: DemoChatRequest, user: User = Depends(get_current_user),
                    db=Depends(get_db)):
    if not await fixed_window_allow(f"demo-chat:{user.id}", limit=30, window_seconds=3600):
        raise HTTPException(429, "demo rate limit exceeded (30 per hour)")
    from ..models import Operator
    operator = await db.get(Operator, user.operator_id)
    system_prompt = build_system_prompt(
        operator_name=operator.name if operator else "the bus operator",
        passenger_name=payload.passenger_name,
        route_name=payload.route_name,
        bus_number=payload.bus_number,
        driver_name=payload.driver_name,
    )

    if not settings.gemini_api_key:
        return DemoChatResponse(
            reply="Demo brain offline: the platform needs a GEMINI_API_KEY configured.",
            engine="unavailable",
        )

    convo = [t.model_dump() for t in payload.conversation]
    if convo and convo[-1]["speaker"] != "passenger":
        raise HTTPException(422, "conversation must end with a passenger turn")
    parts = []
    from ..voice.gemini_stream import sentence_chunks
    async for sentence in sentence_chunks(convo, system_prompt):
        parts.append(sentence)
    return DemoChatResponse(reply=" ".join(parts) or "Sorry, could you repeat that?", engine="gemini")
