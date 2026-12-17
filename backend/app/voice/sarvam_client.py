"""Streaming WebSocket clients for Sarvam STT (saaras) and TTS (bulbul).

Designed to be vendor-faithful but transport-injectable: tests connect these
clients to mock WebSocket servers speaking the same message protocol.
"""
import asyncio
import base64
import json
import logging
from typing import AsyncIterator, Optional
from urllib.parse import quote

import websockets

from ..config import settings

log = logging.getLogger(__name__)


class SarvamSTTClient:
    """Realtime streaming speech-to-text (saaras:v4) over WebSocket.

    Wire protocol (Sarvam realtime API):
      connect: wss://api.sarvam.ai/speech-to-text-realtime/ws?<params>
      client -> {"event": "audio_input", "audio": <base64 mulaw 8khz>}
      client -> {"event": "end"}  (graceful close)
      server -> {"event": "session.begin"} / {"event": "vad.speech_start"} /
                {"event": "vad.speech_end"} / {"event": "transcript.partial", "text": ...} /
                {"event": "transcript.final", "text": ...} / {"event": "error", ...}

    Events are normalized into the pipeline's internal schema:
      {"type": "vad.speech_start"}, {"type": "transcript.final", "data": {"transcript": ...}}
    Audio is sent as raw mulaw — the API accepts it natively at 8khz, which is
    exactly what Plivo delivers, so no decode/encode roundtrip is needed.
    """

    REALTIME_URL = "wss://api.sarvam.ai/speech-to-text-realtime/ws"
    DOMAIN_KEYTERMS = [
        # Safety phrases are intentionally not force-biased: keyterm biasing can
        # hallucinate severe accusations from noisy short speech. Clear natural
        # speech is still recognized, while ordinary service vocabulary benefits.
        "lost luggage", "AC cooling", "late arrival", "staff behavior",
        "overcharging", "boarding issue", "bus cleanliness",
    ]

    def __init__(self, url: Optional[str] = None, api_key: Optional[str] = None,
                 language: str = "hi-IN"):
        self.api_key = api_key if api_key is not None else settings.sarvam_api_key
        self.language = language
        base = url or settings.sarvam_stt_ws_url
        if "language_code=" not in base:
            keyterms = quote(json.dumps(self.DOMAIN_KEYTERMS, ensure_ascii=False, separators=(",", ":")), safe="")
            params = (f"language_code={language}&model=saaras%3Av4&stream_type=fast&encoding=mulaw"
                      f"&sample_rate=8000&silence_duration_ms=1500&return_timestamps=true&mode=translit&keyterms={keyterms}")
            base = f"{base}{'&' if '?' in base else '?'}{params}"
        self.url = base
        self.ws = None
        self._rx_task: Optional[asyncio.Task] = None
        self.events: asyncio.Queue[dict] = asyncio.Queue()
        self._closed = False

    async def connect(self):
        headers = {}
        if self.api_key:
            headers["Api-Subscription-Key"] = self.api_key
        self.ws = await websockets.connect(self.url, additional_headers=headers or None)
        self._rx_task = asyncio.create_task(self._recv_loop())

    @staticmethod
    def _normalize(msg: dict) -> Optional[dict]:
        """Translate realtime-API events into the pipeline's internal schema."""
        event = msg.get("event", "")
        if event in ("vad.speech_start", "vad.speech_end"):
            return {"type": event, "data": {
                "utterance_idx": msg.get("utterance_idx"),
                "confidence": msg.get("confidence"),
                "speech_end_s": msg.get("speech_end_s"),
            }}
        if event == "transcript.final":
            detected = msg.get("language") or msg.get("language_code") or ""
            return {"type": "transcript.final",
                    "data": {
                        "transcript": msg.get("text", ""),
                        "language_code": detected,
                        "language_confidence": msg.get("language_confidence"),
                        "utterance_idx": msg.get("utterance_idx"),
                        "start_s": msg.get("start_s"),
                        "end_s": msg.get("end_s"),
                        "speech_start_s": msg.get("speech_start_s"),
                        "speech_end_s": msg.get("speech_end_s"),
                    }}
        if event == "transcript.partial":
            return {"type": "transcript.partial", "data": {
                "transcript": msg.get("text", ""),
                "utterance_idx": msg.get("utterance_idx"),
                "language_code": msg.get("language") or msg.get("language_code") or "",
            }}
        if event == "error":
            return {"type": "error", "data": msg}
        return None  # session.begin, pong, config.updated, vad noise — not consumed

    async def _recv_loop(self):
        try:
            async for raw in self.ws:
                try:
                    msg = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    continue
                norm = self._normalize(msg)
                if norm:
                    await self.events.put(norm)
        except websockets.ConnectionClosed:
            pass
        finally:
            await self.events.put({"type": "closed"})

    async def send_audio(self, mulaw_bytes: bytes):
        """Send raw mulaw 8khz audio (as delivered by Plivo)."""
        if self.ws is None or self._closed:
            return
        payload = {"event": "audio_input", "audio": base64.b64encode(mulaw_bytes).decode("ascii")}
        try:
            await self.ws.send(json.dumps(payload))
        except websockets.ConnectionClosed:
            self._closed = True

    async def flush(self):
        if self.ws and not self._closed:
            try:
                await self.ws.send(json.dumps({"event": "flush"}))
            except websockets.ConnectionClosed:
                pass

    async def close(self):
        self._closed = True
        if self.ws:
            try:
                await self.ws.send(json.dumps({"event": "end"}))
            except Exception:
                pass
        if self._rx_task:
            self._rx_task.cancel()
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass


class SarvamTTSClient:
    """Streaming text-to-speech over WebSocket.

    Protocol:
      client -> {"type": "config", "data": {"target_language_code": "hi-IN", "speaker": "anushka", "sample_rate": 8000, "output_encoding": "linear16"}}
      client -> {"type": "text", "data": {"text": "..."}}
      client -> {"type": "flush"}
      server -> {"type": "audio", "data": {"audio": <base64 pcm16 8khz>}}
    """

    # bulbul:v4-flash speakers are language- and style-specific; conversational
    # or customer-service voices suit a feedback caller. keyed by language prefix.
    SPEAKERS = {
        "hi": "kavya_hi_conversational",
        "mr": "ishita_mr_conversational",
        "en": "ishita_en_customer",
        "bn": "roopa_bn_conversational",
        "gu": "pooja_gu_conversational",
        "kn": "chaitra_kn_conversation",
        "pa": "anand_pa_conversation",
        "ta": "gokul_ta_narration",
        "te": "kavitha_te_conversation",
    }
    DEFAULT_SPEAKER = "kavya_hi_conversational"

    def __init__(self, url: Optional[str] = None, api_key: Optional[str] = None,
                 language: str = "hi-IN", speaker: Optional[str] = None):
        self.url = url or settings.sarvam_tts_ws_url
        self.api_key = api_key if api_key is not None else settings.sarvam_api_key
        self.language = language
        if speaker is None:
            speaker = self.SPEAKERS.get((language or "hi").split("-")[0], self.DEFAULT_SPEAKER)
        self.speaker = speaker
        self.ws = None

    async def connect(self):
        headers = {}
        if self.api_key:
            headers["Api-Subscription-Key"] = self.api_key
        url = self.url
        if "send_completion_event" not in url:
            url += ("&" if "?" in url else "?") + "send_completion_event=true"
        self.ws = await websockets.connect(url, additional_headers=headers or None)
        await self.ws.send(json.dumps({
            "type": "config",
            "data": {
                "language_code": self.language,
                "speaker": self.speaker,
                "speech_sample_rate": 8000,
                "output_audio_codec": "linear16",
                "pace": 1.05,
            },
        }))

    async def synthesize_stream(self, sentences: AsyncIterator[str]) -> AsyncIterator[bytes]:
        """Feed sentences and yield pcm16 audio chunks as they arrive."""
        send_task = asyncio.create_task(self._feed(sentences))
        got_audio = False
        try:
            while True:
                try:
                    # bulbul:v4-flash never emits audio.end: once synthesis of the
                    # flushed text completes, the socket simply goes quiet. Treat a
                    # silence gap after real audio as end-of-utterance; before any
                    # audio allow generous time for first-chunk latency.
                    timeout = 1.0 if got_audio else 15.0
                    raw = await asyncio.wait_for(self.ws.recv(), timeout=timeout)
                except asyncio.TimeoutError:
                    if got_audio:
                        break  # utterance finished — socket went quiet
                    raise TimeoutError("TTS produced no audio within 15s")
                except websockets.ConnectionClosed:
                    break
                try:
                    msg = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    continue
                if msg.get("type") == "audio":
                    got_audio = True
                    yield base64.b64decode(msg["data"]["audio"])
                elif msg.get("type") in ("audio.end", "event", "final"):
                    break  # completion event after flush (send_completion_event=true)
                elif msg.get("type") == "error":
                    raise RuntimeError(f"sarvam TTS error: {msg.get('data', {}).get('message', msg)}")
        except websockets.ConnectionClosed:
            pass
        finally:
            send_task.cancel()
            try:
                await send_task
            except (asyncio.CancelledError, Exception):
                pass

    async def _feed(self, sentences: AsyncIterator[str]):
        try:
            async for sentence in sentences:
                await self.ws.send(json.dumps({"type": "text", "data": {"text": sentence}}))
            await self.ws.send(json.dumps({"type": "flush"}))
        except websockets.ConnectionClosed:
            pass

    async def close(self):
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass
