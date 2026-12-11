"""Sentence-chunked streaming LLM response generation using Gemini Flash.

The google-genai import is lazy so tests / local dev don't require the package
or network. A client factory can be injected for testing.
"""
import logging
from typing import AsyncIterator, Callable, Optional

from ..config import settings

log = logging.getLogger(__name__)

SYSTEM_PROMPT_TEMPLATE = """You are a warm, concise post-journey feedback caller for {operator_name}, an Indian intercity bus operator.
You are speaking with {passenger_name} about their {route_name} journey on bus {bus_number} (driver: {driver_name}).

Rules:
- Respond in the SAME language the passenger uses: Hindi, Marathi, English, or natural Hinglish code-switching.
- Maximum 2 short sentences per response, with only one follow-up question. Be warm, human, and empathetic — never robotic.
- Keep the whole call under 45 seconds when possible. Never repeat a topic or answer the passenger already gave.
- Cover these topics naturally over the conversation: overall comfort, AC/cooling and cleanliness, staff/driver behavior, timeliness.
- If the passenger reports something serious (safety, harassment, lost luggage), acknowledge it with genuine concern and assure escalation.
- NEVER pitch promotions, offers, or marketing. This is a TRAI-compliant service feedback call only.
- When the feedback is complete or the passenger wants to end, thank them warmly and say goodbye.
"""

SENTENCE_ENDINGS = (".", "?", "!", "\u0964")  # includes Hindi danda


def build_system_prompt(operator_name: str, passenger_name: str, route_name: str,
                        bus_number: str, driver_name: str) -> str:
    return SYSTEM_PROMPT_TEMPLATE.format(
        operator_name=operator_name, passenger_name=passenger_name,
        route_name=route_name, bus_number=bus_number, driver_name=driver_name,
    )


def _default_client_factory():
    from google import genai  # lazy import
    return genai.Client(api_key=settings.gemini_api_key,
                        http_options={"api_version": "v1beta", "timeout": 15000})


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


async def stream_gemini_response(
    conversation: list[dict],
    system_prompt: str,
    client_factory: Optional[Callable] = None,
) -> AsyncIterator[str]:
    """Stream LLM output for the conversation, yielding text chunks as they arrive.

    `conversation` is a list of {"speaker": "passenger"|"agent", "text": ...}.
    The caller is responsible for sentence buffering on top of these chunks.
    """
    factory = client_factory or _default_client_factory
    client = factory()

    contents = []
    for turn in conversation:
        role = "user" if turn["speaker"] == "passenger" else "model"
        contents.append({"role": role, "parts": [{"text": turn["text"]}]})
    if not contents:
        return
    if contents[-1]["role"] != "user":
        raise ValueError("conversation must end with a passenger turn")

    # Gemini 3 uses thinking_level; low keeps voice responses fast while remaining valid.
    config = {"system_instruction": system_prompt, "temperature": 0.6,
              "max_output_tokens": 256, "thinking_config": {"thinking_level": "LOW"}}

    async def _gen():
        # google-genai async streaming
        stream = await client.aio.models.generate_content_stream(
            model=settings.gemini_model, contents=contents, config=config,
        )
        async for chunk in stream:
            text = getattr(chunk, "text", None)
            if text:
                yield text

    async for piece in _gen():
        yield piece


async def sentence_chunks(conversation: list[dict], system_prompt: str,
                          client_factory: Optional[Callable] = None) -> AsyncIterator[str]:
    """Stream the LLM response buffered into complete sentences."""
    buffer = ""
    async for piece in stream_gemini_response(conversation, system_prompt, client_factory):
        buffer += piece
        sentences, buffer = split_sentences(buffer)
        for s in sentences:
            yield s
    if buffer.strip():
        yield buffer.strip()
