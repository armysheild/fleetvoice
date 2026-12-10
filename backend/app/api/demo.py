"""Browser live-demo endpoint: runs the exact production conversation logic
(system prompt, turn structure, sentence chunking) through Gemini — the same
brain as real telephony calls. Speech transport happens in the browser via the
Web Speech API instead of Plivo/Sarvam.
"""
import logging

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ..auth import get_current_user
from ..config import settings
from ..database import get_db
from ..models import User
from ..voice.gemini_stream import build_system_prompt

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/demo", tags=["demo"])



class DemoTurn(BaseModel):
    speaker: str  # "passenger" | "agent"
    text: str


class DemoChatRequest(BaseModel):
    passenger_name: str = "Demo Passenger"
    route_name: str = "Aurangabad to Pune"
    bus_number: str = "MH-20-BL-4512"
    driver_name: str = "Ramesh Pawar"
    language: str = "hi-IN"
    conversation: list[DemoTurn]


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
    parts = []
    from ..voice.gemini_stream import sentence_chunks
    async for sentence in sentence_chunks(convo, system_prompt):
        parts.append(sentence)
    return DemoChatResponse(reply=" ".join(parts) or "Sorry, could you repeat that?", engine="gemini")
