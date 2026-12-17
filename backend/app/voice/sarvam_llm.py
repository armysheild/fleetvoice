"""Sarvam 105B chat integration for streaming voice replies and structured extraction."""
import json
import logging
from typing import AsyncIterator, Callable, Optional

import httpx

from ..config import settings

log = logging.getLogger(__name__)

SYSTEM_PROMPT_TEMPLATE = """You are a warm, concise post-journey feedback caller for {operator_name}, an Indian intercity bus operator.
You are speaking with {passenger_name} about their {route_name} journey on bus {bus_number} (driver: {driver_name}).

Rules:
- You are the feedback agent speaking on behalf of the operator; never imitate or speak as the passenger.
- Respond in the SAME language the passenger uses. Supported voice languages include Hindi, Marathi, English, Bengali, Gujarati, Kannada, Punjabi, Tamil, Telugu, and natural code-switching such as Hinglish. If the passenger uses a language outside this list, use simple Hindi unless they clearly prefer English.
- Maximum 2 short sentences per response. Ask exactly one simple follow-up question per turn; never bundle multiple aspects into the same question. For example, never ask "AC aur safai kaisi thi?" because AC and cleanliness are separate; ask only "AC kaisa tha?" in that turn. Be warm, human, and empathetic — never robotic.
- Keep the whole call under 45 seconds when possible. Never repeat a topic or answer the passenger already gave.
- Cover these topics naturally over the conversation, one at a time: departure/arrival timeliness, staff/driver behavior, AC/cooling, cleanliness, then overall comfort. Timeliness is operationally important and must be prioritized early.
- If the passenger only greets you (for example "hello", "hi", or "namaste") or asks whether you are audible, do not treat that as journey feedback; greet them briefly and repeat the overall journey question. If the passenger is silent, unclear, or the transcript looks like noise, do not treat it as positive feedback. The exact marker "[unclear noise or no audible answer]" is system-generated and means the passenger gave no usable response. Politely ask the same question once more or move on without recording an answer.
- If the passenger clearly reports something serious (safety, harassment, lost luggage), acknowledge it with genuine concern and assure escalation. If a severe phrase is isolated, noisy, or appears unrelated to the current question, politely confirm what the passenger meant before treating it as a confirmed serious complaint.
- NEVER pitch promotions, offers, or marketing. This is a TRAI-compliant service feedback call only.
- When the feedback is complete or the passenger wants to end, thank them warmly and say goodbye once. After starting the final goodbye, do not ask another question and do not add a second closing message.
"""

SENTENCE_ENDINGS = (".", "?", "!", "\u0964")  # includes Hindi danda


def build_system_prompt(operator_name: str, passenger_name: str, route_name: str,
                        bus_number: str, driver_name: str) -> str:
    return SYSTEM_PROMPT_TEMPLATE.format(
        operator_name=operator_name, passenger_name=passenger_name,
        route_name=route_name, bus_number=bus_number, driver_name=driver_name,
    )


def split_sentences(buffer: str) -> tuple[list[str], str]:
    """Split a buffer into complete sentences and the remaining partial text."""
    sentences = []
    last_end = 0
    for i, ch in enumerate(buffer):
        if ch in SENTENCE_ENDINGS:
            sentences.append(buffer[last_end:i + 1].strip())
            last_end = i + 1
    remainder = buffer[last_end:]
    return [s for s in sentences if s], remainder


def _default_client_factory():
    return httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0))


def _headers(session_id: str | None = None) -> dict[str, str]:
    headers = {
        "api-subscription-key": settings.sarvam_api_key,
        "Content-Type": "application/json",
    }
    if session_id:
        headers["x-session-affinity"] = session_id
    return headers


def _chat_messages(conversation: list[dict], system_prompt: str) -> list[dict]:
    messages = [{"role": "system", "content": system_prompt}]
    for turn in conversation:
        role = "user" if turn["speaker"] == "passenger" else "assistant"
        messages.append({"role": role, "content": turn["text"]})
    return messages


async def stream_sarvam_response(
    conversation: list[dict],
    system_prompt: str,
    client_factory: Optional[Callable] = None,
    session_id: str | None = None,
) -> AsyncIterator[str]:
    """Stream Sarvam chat completion content chunks in OpenAI-compatible SSE format."""
    if client_factory is None and not settings.sarvam_api_key:
        raise RuntimeError("SARVAM_API_KEY is required for conversation generation")
    factory = client_factory or _default_client_factory
    payload = {
        "model": settings.sarvam_conversation_model,
        "messages": _chat_messages(conversation, system_prompt),
        "temperature": 0.6,
        "max_tokens": 256,
        "stream": True,
        "stream_options": {"include_usage": True},
    }

    async with factory() as client:
        async with client.stream(
            "POST", settings.sarvam_chat_api_url,
            headers=_headers(session_id), json=payload,
        ) as resp:
            if resp.status_code >= 400:
                detail = (await resp.aread()).decode(errors="replace")[:500]
                raise RuntimeError(f"Sarvam chat stream failed with HTTP {resp.status_code}: {detail}")
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = event.get("choices") or []
                if not choices:
                    continue  # final usage chunk has no choices
                delta = choices[0].get("delta") or {}
                text = delta.get("content")
                if text:
                    yield text


async def complete_sarvam_json(
    prompt: str,
    schema: dict,
    model: str | None = None,
    max_tokens: int = 1024,
    temperature: float = 0.1,
    client_factory: Optional[Callable] = None,
) -> dict:
    """Run one structured Sarvam chat completion and return parsed JSON."""
    if client_factory is None and not settings.sarvam_api_key:
        raise RuntimeError("SARVAM_API_KEY is required for structured extraction")
    factory = client_factory or _default_client_factory
    json_schema = dict(schema)
    json_schema.setdefault("strict", True)
    payload = {
        "model": model or settings.sarvam_extraction_model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_schema", "json_schema": json_schema},
    }
    async with factory() as client:
        resp = await client.post(
            settings.sarvam_chat_api_url,
            headers=_headers(), json=payload,
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"Sarvam structured completion failed with HTTP {resp.status_code}: {resp.text[:500]}")
    content = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")
    return json.loads(content)


async def sentence_chunks(conversation: list[dict], system_prompt: str,
                          client_factory: Optional[Callable] = None,
                          session_id: str | None = None) -> AsyncIterator[str]:
    """Stream the LLM response buffered into complete sentences."""
    buffer = ""
    async for piece in stream_sarvam_response(conversation, system_prompt, client_factory, session_id):
        buffer += piece
        sentences, buffer = split_sentences(buffer)
        for sentence in sentences:
            yield sentence
    if buffer.strip():
        yield buffer.strip()
