"""Browser live-demo endpoint: runs the production Sarvam LLM conversation
logic with authenticated Sarvam microphone streaming.
"""
import logging

from typing import Literal
import asyncio
import json
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from ..auth import get_current_user
from ..config import settings
from ..database import SessionLocal, get_db
from ..models import User
from ..redis_client import fixed_window_allow, get_redis
from ..voice.codec import pcm16_to_mulaw
from ..voice.sarvam_llm import build_system_prompt
from ..voice.sarvam_client import SarvamSTTClient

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


def opening_greeting(passenger_name: str, route_name: str, bus_number: str, operator_name: str,
                     language: str = "hi-IN") -> str:
    if language.startswith("en"):
        return (
            f"Namaste {passenger_name}, this is a short automated feedback call from "
            f"{operator_name} for your {route_name} journey on bus {bus_number}. How was your overall journey?"
        )
    return (
        f"Namaste {passenger_name}, {operator_name} ki {route_name} journey, bus {bus_number}, "
        "ke liye ye short automated feedback call hai. Aapki overall journey kaisi rahi?"
    )


@router.post("/stt-ticket")
async def create_stt_ticket(user: User = Depends(get_current_user)):
    """Issue a short-lived one-time ticket for the demo STT WebSocket.

    Browser WebSockets cannot send Authorization headers. A one-time ticket
    avoids placing reusable JWTs in websocket URLs and application access logs.
    """
    if not await fixed_window_allow(f"demo-stt-ticket:{user.id}", limit=60, window_seconds=3600):
        raise HTTPException(429, "demo speech ticket rate limit exceeded")
    ticket = secrets.token_urlsafe(32)
    await get_redis().set(f"demo-stt-ticket:{ticket}", user.id, ex=60)
    return {"ticket": ticket, "expires_in": 60}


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

    if not settings.sarvam_api_key:
        return DemoChatResponse(
            reply="Demo brain offline: the platform needs a SARVAM_API_KEY configured.",
            engine="unavailable",
        )

    convo = [t.model_dump() for t in payload.conversation]
    if convo and convo[-1]["speaker"] != "passenger":
        raise HTTPException(422, "conversation must end with a passenger turn")
    parts = []
    from ..voice.sarvam_llm import sentence_chunks
    async for sentence in sentence_chunks(convo, system_prompt, session_id=f"demo-{user.id}"):
        parts.append(sentence)
    return DemoChatResponse(reply=" ".join(parts) or "Sorry, could you repeat that?", engine="sarvam")


async def _websocket_user(ticket: str) -> User | None:
    if not ticket:
        return None
    key = f"demo-stt-ticket:{ticket}"
    redis = get_redis()
    try:
        user_id = await redis.getdel(key)
    except AttributeError:
        user_id = await redis.get(key)
        if user_id:
            await redis.delete(key)
    if not user_id:
        return None
    async with SessionLocal() as db:
        user = await db.get(User, str(user_id))
    return user if user and user.is_active else None


@router.websocket("/ws/stt")
async def demo_stt_ws(websocket: WebSocket):
    """Authenticated browser-microphone bridge into production Sarvam STT.

    The browser sends little-endian PCM16 mono audio already resampled to 8kHz.
    This endpoint converts it to the same mulaw wire format Plivo uses, so the
    live demo exercises the production STT path rather than browser-specific
    Web Speech recognition.
    """
    user = await _websocket_user(websocket.query_params.get("ticket", ""))
    if not user:
        await websocket.close(code=4401)
        return
    language = websocket.query_params.get("language", "auto")
    if language != "auto" and not re.fullmatch(r"[a-z]{2}-IN", language):
        language = "auto"

    await websocket.accept()
    if not settings.sarvam_api_key:
        await websocket.send_text(json.dumps({
            "type": "error", "data": {"message": "Sarvam API key is not configured"},
        }))
        await websocket.close(code=1011)
        return

    stt = SarvamSTTClient(language=language)
    try:
        await stt.connect()
    except Exception as e:
        log.warning("demo Sarvam STT connect failed for user %s: %s", user.id, e)
        await websocket.send_text(json.dumps({
            "type": "error", "data": {"message": "could not connect to speech recognition"},
        }))
        await websocket.close(code=1011)
        return

    async def forward_vendor_events():
        try:
            while True:
                event = await stt.events.get()
                await websocket.send_text(json.dumps(event))
                if event.get("type") == "closed":
                    break
        except Exception:
            pass

    async def receive_browser_audio():
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            pcm = message.get("bytes")
            if pcm:
                if len(pcm) % 2:
                    pcm = pcm[:-1]
                if pcm:
                    await stt.send_audio(pcm16_to_mulaw(pcm))
                continue
            text = message.get("text")
            if not text:
                continue
            try:
                control = json.loads(text)
            except json.JSONDecodeError:
                continue
            if control.get("type") in {"flush", "end"}:
                await stt.flush()

    vendor_task = asyncio.create_task(forward_vendor_events())
    try:
        # A single answer should be short; cap the stream so abandoned browser
        # sessions cannot keep paid vendor recognition open indefinitely.
        await asyncio.wait_for(receive_browser_audio(), timeout=35)
    except (WebSocketDisconnect, RuntimeError):
        pass
    except asyncio.TimeoutError:
        try:
            await websocket.send_text(json.dumps({
                "type": "error", "data": {"message": "listening timed out"},
            }))
        except Exception:
            pass
    finally:
        vendor_task.cancel()
        await stt.close()
        try:
            await websocket.close()
        except Exception:
            pass
