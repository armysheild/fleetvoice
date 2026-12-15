"""Bidirectional Plivo WebSocket call handler.

Owns the full low-latency turn loop:
  Plivo media (mulaw 8k) -> decode -> Sarvam STT -> transcripts -> Sarvam LLM
  -> sentence chunks -> Sarvam TTS -> paced 20ms outbound frames -> Plivo.

Key design decisions:
- Generation counter for barge-in: every interruption bumps the generation;
  stale audio belonging to older generations is dropped, never played.
- 600ms post-final debounce: if the passenger resumes speaking within the
  window, the pending agent response is cancelled (avoids talking over them).
- Outbound pacer: audio leaves at strict realtime 20ms/frame regardless of
  how fast TTS synthesizes, keeping Plivo's jitter buffer shallow and the
  stereo recording sample-aligned.
"""
import asyncio
import base64
import json
import logging
import re
import time

import httpx
from datetime import datetime, timezone
from typing import Optional

from fastapi import WebSocket, WebSocketDisconnect

from ..database import SessionLocal
from ..models import Bus, CallJob, CallStatus, Operator, Trip
from ..redis_client import save_transcript
from ..storage import put_recording
from .codec import mulaw_to_pcm16, pcm16_to_mulaw
from .sarvam_llm import build_system_prompt, sentence_chunks
from .recorder import BYTES_PER_FRAME, StereoRecorder
from .sarvam_client import SarvamSTTClient, SarvamTTSClient

log = logging.getLogger(__name__)

ENDPOINTING_DEBOUNCE_S = 0.35
MAX_TURNS = 8
CLOSING_BUFFER_SECONDS = 12

GOODBYE_MARKERS = (
    "alvida", "अलविदा", "goodbye", "bye",
    "aapka din shubh", "आपका दिन शुभ",
    "apna khayal", "apna khyal", "अपना ख्याल", "अपना ख़याल",
    "khayal rakhiyega", "khyal rakhiyega", "take care",
    "have a great day", "have a nice day",
)


def is_goodbye_text(text: str) -> bool:
    """Detect terminal farewells in both romanized Hindi and Indian scripts."""
    normalized = re.sub(r"\s+", " ", (text or "").lower()).strip()
    return any(marker in normalized for marker in GOODBYE_MARKERS)


UNCLEAR_TRANSCRIPT = "[unclear noise or no audible answer]"
AUTO_LANGUAGE = "auto"
DEFAULT_VOICE_LANGUAGE = "hi-IN"
SERIOUS_CONFIRMATION_LINES = {
    "hi": "Maaf kijiye, awaaz clear nahi thi. Kya aap driver ki rash driving ki baat kar rahe hain?",
    "mr": "माफ करा, आवाज स्पष्ट नव्हता. तुम्ही driver च्या rash driving बद्दल बोलत होता का?",
    "en": "Sorry, the audio was unclear. Were you saying that the driver was driving rashly?",
}


def is_uncertain_serious_driving_report(text: str) -> bool:
    """Short isolated severe-driving phrases need confirmation, not instant escalation."""
    normalized = re.sub(r"[.!?,।\s]+", " ", (text or "").lower()).strip()
    severe = re.search(r"rash\s+driving|dangerous\s+driving|रश\s+ड्राइविंग|रैश\s+ड्राइविंग", normalized)
    return bool(severe and len(normalized.split()) <= 5)


CLOSING_LINES = {
    "hi": "धन्यवाद! आपकी प्रतिक्रिया हमारे लिए बहुत महत्वपूर्ण है। आपका दिन शुभ हो।",
    "mr": "धन्यवाद! तुमचा अभिप्राय आमच्यासाठी खूप महत्त्वाचा आहे. तुमचा दिवस शुभ हो.",
    "en": "Thank you for your feedback. Have a great day. Goodbye.",
    "bn": "ধন্যবাদ! আপনার মতামত আমাদের কাছে খুবই গুরুত্বপূর্ণ। আপনার দিনটি শুভ হোক।",
    "gu": "આભાર! તમારો અભિપ્રાય અમારા માટે ખૂબ મહત્વનો છે. તમારો દિવસ શુભ રહે.",
    "kn": "ಧನ್ಯವಾದ! ನಿಮ್ಮ ಅಭಿಪ್ರಾಯ ನಮಗೆ ತುಂಬಾ ಮುಖ್ಯ. ನಿಮ್ಮ ದಿನ ಶುಭವಾಗಲಿ.",
    "pa": "ਧੰਨਵਾਦ! ਤੁਹਾਡਾ ਸੁਝਾਅ ਸਾਡੇ ਲਈ ਬਹੁਤ ਮਹੱਤਵਪੂਰਨ ਹੈ। ਤੁਹਾਡਾ ਦਿਨ ਸ਼ੁਭ ਹੋਵੇ।",
    "ta": "நன்றி! உங்கள் கருத்து எங்களுக்கு மிகவும் முக்கியமானது. உங்கள் நாள் நன்றாக அமையட்டும்.",
    "te": "ధన్యవాదాలు! మీ అభిప్రాయం మాకు చాలా ముఖ్యమైనది. మీ రోజు శుభంగా ఉండాలని కోరుకుంటున్నాము.",
}


def canonical_voice_language(value: str | None) -> Optional[str]:
    """Return a Sarvam Indian voice-language code for supported TTS languages."""
    raw = (value or "").strip().replace("_", "-")
    if not raw or raw == AUTO_LANGUAGE:
        return None
    lang = raw.split("-", 1)[0].lower()
    if lang not in CLOSING_LINES:
        return None
    return f"{lang}-IN"


class OutboundPacer:
    """Drains outbound PCM at strict realtime 20ms frames."""

    def __init__(self, send_frame, recorder: StereoRecorder):
        self._buf = bytearray()
        self._send_frame = send_frame  # async callable(mulaw_frame_bytes)
        self._recorder = recorder
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._lock = asyncio.Lock()

    async def start(self):
        self._running = True
        self._task = asyncio.create_task(self._loop())

    async def push(self, pcm16: bytes):
        async with self._lock:
            self._buf.extend(pcm16)

    async def purge(self):
        async with self._lock:
            self._buf.clear()

    async def _loop(self):
        while self._running:
            await asyncio.sleep(0.02)
            async with self._lock:
                if len(self._buf) >= BYTES_PER_FRAME:
                    frame = bytes(self._buf[:BYTES_PER_FRAME])
                    del self._buf[:BYTES_PER_FRAME]
                elif self._buf:
                    # Flush the final short tail as a zero-padded 20ms frame.
                    # Without this, the tail would remain buffered forever and
                    # drain() would never permit goodbye playback/hangup to finish.
                    frame = bytes(self._buf).ljust(BYTES_PER_FRAME, b"\x00")
                    self._buf.clear()
                else:
                    frame = None
            if frame is not None:
                await self._recorder.add_outbound(frame)
                await self._send_frame(frame)

    async def drain(self):
        """Wait until all buffered audio has been transmitted."""
        while True:
            async with self._lock:
                if not self._buf:
                    return
            await asyncio.sleep(0.02)

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass


class VoiceCallSession:
    def __init__(self, ws: WebSocket, call_job_id: str,
                 stt_factory=SarvamSTTClient, tts_factory=SarvamTTSClient,
                 llm_client_factory=None):
        self.ws = ws
        self.call_job_id = call_job_id
        self.stt_factory = stt_factory
        self.tts_factory = tts_factory
        self.llm_client_factory = llm_client_factory

        self.stream_id: Optional[str] = None
        # drachtio is only the WebSocket subprotocol used by Plivo's media
        # infrastructure; the payload itself is Plivo's JSON audio-stream schema.
        self.stream_encoding = "audio/x-mulaw"
        self.generation = 0
        self.transcript: list[dict] = []
        self.started_at = time.monotonic()
        self.ended_at: Optional[float] = None
        self.recorder = StereoRecorder()
        self.pacer: Optional[OutboundPacer] = None
        self.stt: Optional[SarvamSTTClient] = None
        self._tts = None
        self._tts_language: Optional[str] = None
        self._tts_lock = asyncio.Lock()

        self._response_task: Optional[asyncio.Task] = None
        self._debounce_task: Optional[asyncio.Task] = None
        self._pending_finals: list[str] = []
        self._utterance_partials: dict[int, list[str]] = {}
        self._utterance_vad_confidence: dict[int, float] = {}
        self._stopped = asyncio.Event()
        self._opening_done = asyncio.Event()
        self._opening_done.set()
        self._passenger_speaking = False
        self._turns = 0
        self._initiated_hangup = False
        self._goodbye_started = False
        self._watchdog_task: Optional[asyncio.Task] = None
        self._hangup_task: Optional[asyncio.Task] = None

        self.job: Optional[CallJob] = None
        self.operator: Optional[Operator] = None
        self.trip: Optional[Trip] = None
        self.bus: Optional[Bus] = None
        self.detected_language: Optional[str] = None

    # ---------------- plumbing ----------------

    async def _send_json(self, payload: dict):
        try:
            await self.ws.send_text(json.dumps(payload))
        except Exception:
            pass

    async def _send_audio_frame(self, pcm16_frame: bytes):
        linear16 = "l16" in self.stream_encoding
        payload_audio = pcm16_frame if linear16 else pcm16_to_mulaw(pcm16_frame)
        await self._send_json({
            "event": "playAudio",
            "media": {
                "payload": base64.b64encode(payload_audio).decode("ascii"),
                "contentType": "audio/x-l16" if linear16 else "audio/x-mulaw",
                "sampleRate": 8000,
            },
        })

    async def _clear_audio(self):
        await self._send_json({"event": "clearAudio", "streamId": self.stream_id or ""})

    # ---------------- lifecycle ----------------

    async def run(self):
        requested = self.ws.headers.get("sec-websocket-protocol", "")
        subprotocol = "audio.drachtio.org" if "audio.drachtio.org" in requested else None
        await self.ws.accept(subprotocol=subprotocol)
        await self._load_context()
        await self.recorder.start()
        self.pacer = OutboundPacer(self._send_audio_frame, self.recorder)
        await self.pacer.start()
        self._watchdog_task = asyncio.create_task(self._time_limit_watchdog())

        tasks = []
        try:
            # Start consuming Plivo immediately after the upgrade instead of
            # waiting for vendor STT setup; media can arrive within milliseconds.
            tasks = [asyncio.create_task(self._plivo_rx_loop())]

            self.stt = self.stt_factory(language=self.job.preferred_language or AUTO_LANGUAGE)
            try:
                await self.stt.connect()
                tasks.append(asyncio.create_task(self._stt_event_loop()))
            except Exception as e:
                log.error("STT connect failed for job %s: %s", self.call_job_id, e)

            await self._stopped.wait()
            self.ended_at = time.monotonic()
        finally:
            for t in tasks:
                t.cancel()
            if self._watchdog_task:
                self._watchdog_task.cancel()
            await self._finalize()

    async def _load_context(self):
        async with SessionLocal() as db:
            self.job = await db.get(CallJob, self.call_job_id)
            if not self.job:
                raise ValueError(f"unknown call job {self.call_job_id}")
            self.operator = await db.get(Operator, self.job.operator_id)
            self.trip = await db.get(Trip, self.job.trip_id)
            self.bus = await db.get(Bus, self.trip.bus_id) if self.trip else None
            self.job.media_stream_connected = True
            if self.job.status in (CallStatus.DIALING, CallStatus.QUEUED):
                self.job.status = CallStatus.IN_PROGRESS
            await db.commit()

    # ---------------- inbound loops ----------------

    async def _plivo_rx_loop(self):
        first_binary_logged = False
        try:
            while not self._stopped.is_set():
                message = await self.ws.receive()
                if message.get("type") == "websocket.disconnect":
                    break

                binary = message.get("bytes")
                if binary is not None:
                    if not binary:
                        self._stopped.set()
                        break
                    if not first_binary_logged:
                        first_binary_logged = True
                        log.info("first plivo binary audio frame for job %s: %s bytes", self.call_job_id, len(binary))
                    # Plivo's documented protocol sends JSON media events. Ignore
                    # any transport-level binary frame rather than treating it as
                    # authenticated speech using the wrong codec.
                    continue

                raw = message.get("text")
                if raw is None:
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    # drachtio sends one arbitrary metadata text frame immediately
                    # after connect; it is not necessarily JSON.
                    log.info("plivo metadata for job %s: %.160s", self.call_job_id, raw)
                    continue

                event = msg.get("event") or msg.get("type")
                if event != "media":
                    detail = f" payload={raw[:500]}" if event in {"incorrectPayload", "error"} else ""
                    log.info("plivo ws event for job %s: %s%s", self.call_job_id, event, detail)
                if event == "start":
                    start_data = msg.get("start", {})
                    self.stream_id = start_data.get("streamId") or msg.get("streamId")
                    self.stream_encoding = (start_data.get("mediaFormat") or {}).get("encoding") or self.stream_encoding
                    self._opening_done.clear()
                    asyncio.create_task(self._speak_opening())
                elif event == "media":
                    payload = msg.get("media", {}).get("payload", "")
                    if payload:
                        audio_bytes = base64.b64decode(payload)
                        if "l16" in self.stream_encoding:
                            pcm = bytes(audio_bytes[:len(audio_bytes) - (len(audio_bytes) % 2)])
                            mulaw_bytes = pcm16_to_mulaw(pcm)
                        else:
                            mulaw_bytes = audio_bytes
                            pcm = mulaw_to_pcm16(mulaw_bytes)
                        await self.recorder.add_inbound(pcm)
                        if self.stt:
                            await self.stt.send_audio(mulaw_bytes)
                elif event == "stop":
                    self._stopped.set()
                    return
        except WebSocketDisconnect as e:
            log.info("plivo ws disconnect for job %s: code=%s reason=%s", self.call_job_id, e.code, e.reason)
        except Exception as e:
            log.exception("plivo rx loop failed for job %s: %s", self.call_job_id, e)
        finally:
            self._stopped.set()

    async def _stt_event_loop(self):
        assert self.stt is not None
        while not self._stopped.is_set():
            try:
                msg = await asyncio.wait_for(self.stt.events.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            mtype = msg.get("type", "")
            if mtype == "closed":
                return
            data = msg.get("data") or {}
            if mtype == "vad.speech_start":
                idx = data.get("utterance_idx")
                try:
                    confidence = float(data.get("confidence"))
                except (TypeError, ValueError):
                    confidence = None
                if idx is not None and confidence is not None:
                    self._utterance_vad_confidence[int(idx)] = confidence
                await self._handle_barge_in(confidence)
            elif mtype == "transcript.partial":
                idx = data.get("utterance_idx")
                text = data.get("transcript", "").strip()
                if idx is not None and text:
                    self._utterance_partials.setdefault(int(idx), []).append(text)
            elif mtype == "transcript.final":
                detected = canonical_voice_language(data.get("language_code"))
                if detected:
                    self.detected_language = detected
                text = data.get("transcript", "").strip()
                if text:
                    if self._is_uncertain_transcript(data):
                        log.info("uncertain STT final for job %s replaced with unclear marker: %r", self.call_job_id, text)
                        text = UNCLEAR_TRANSCRIPT
                    # merge consecutive finals: a passenger's pause should not
                    # split one utterance into two agent turns
                    self._pending_finals.append(text)
                    if self._debounce_task and not self._debounce_task.done():
                        self._debounce_task.cancel()
                    self._debounce_task = asyncio.create_task(self._debounced_response())

    def _is_uncertain_transcript(self, data: dict) -> bool:
        """Conservative noise guard using Sarvam VAD confidence and partial coherence."""
        idx = data.get("utterance_idx")
        if idx is None:
            return False
        idx = int(idx)
        confidence = self._utterance_vad_confidence.get(idx)
        try:
            speech_start = float(data.get("speech_start_s") or data.get("start_s"))
            speech_end = float(data.get("speech_end_s") or data.get("end_s"))
            duration = max(0.0, speech_end - speech_start)
        except (TypeError, ValueError):
            duration = 0.0
        partials = self._utterance_partials.get(idx, [])
        has_partial_evidence = any(p.strip() for p in partials)
        low_vad_confidence = confidence is not None and confidence < 0.75
        final_only_short_audio = not has_partial_evidence and 0 < duration < 2.0
        return low_vad_confidence or final_only_short_audio

    # ---------------- barge-in ----------------

    async def _handle_barge_in(self, confidence: float | None = None):
        if self._goodbye_started or not self._opening_done.is_set():
            return
        if confidence is not None and confidence < 0.75:
            log.info("ignoring low-confidence noise speech_start for job %s: %.2f", self.call_job_id, confidence)
            return
        self._passenger_speaking = True
        self.generation += 1  # invalidate all in-flight playback
        if self._response_task and not self._response_task.done():
            self._response_task.cancel()
        if self.pacer:
            await self.pacer.purge()
        await self._clear_audio()

    # ---------------- speaking ----------------

    def _system_prompt(self) -> str:
        prompt = build_system_prompt(
            operator_name=self.operator.name if self.operator else "the bus operator",
            passenger_name=self.job.passenger_name,
            route_name=self.trip.route_name if self.trip else "bus",
            bus_number=self.bus.bus_number if self.bus else "",
            driver_name=self.trip.driver_name if self.trip else "",
        )
        remaining_ms = self._closing_start_ms() - self._elapsed_ms()
        if remaining_ms <= 12_000:
            prompt += (
                "\nTime constraint: the mandatory call closing is imminent. "
                "Do not ask any new question. Acknowledge the passenger's latest answer "
                "briefly and say one final goodbye now."
            )
        return prompt

    def _explicit_voice_language(self) -> Optional[str]:
        configured = (self.job.preferred_language or AUTO_LANGUAGE).strip()
        if configured == AUTO_LANGUAGE:
            return None
        return canonical_voice_language(configured) or DEFAULT_VOICE_LANGUAGE

    def _speech_language(self) -> str:
        # An explicit CSV/API language remains an operator override. In auto mode
        # the first passenger final transcript selects the language for replies.
        return self._explicit_voice_language() or self.detected_language or DEFAULT_VOICE_LANGUAGE

    def _opening_text(self) -> str:
        operator = self.operator.name if self.operator else "your bus operator"
        route = self.trip.route_name if self.trip else "your recent"
        bus = self.bus.bus_number if self.bus else ""
        name = self.job.passenger_name
        lang = self._speech_language().split("-", 1)[0]
        templates = {
            "en": "Namaste {name}, this is a short automated feedback call from {operator}. How was your {route} journey?",
            "mr": "नमस्कार {name}, {operator} कडून हा छोटा automated feedback call आहे. तुमचा {route} प्रवास कसा होता?",
            "bn": "নমস্কার {name}, {operator} থেকে এটি একটি ছোট automated feedback call। আপনার {route} যাত্রা কেমন ছিল?",
            "gu": "નમસ્તે {name}, {operator} તરફથી આ ટૂંકી automated feedback call છે. તમારી {route} મુસાફરી કેવી રહી?",
            "kn": "ನಮಸ್ತೆ {name}, {operator} ನಿಂದ ಇದು ಚಿಕ್ಕ automated feedback call. ನಿಮ್ಮ {route} ಪ್ರಯಾಣ ಹೇಗಿತ್ತು?",
            "pa": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ {name}, {operator} ਵੱਲੋਂ ਇਹ ਛੋਟੀ automated feedback call ਹੈ। ਤੁਹਾਡੀ {route} ਯਾਤਰਾ ਕਿਵੇਂ ਰਹੀ?",
            "ta": "வணக்கம் {name}, {operator}-லிருந்து இது ஒரு சிறிய automated feedback அழைப்பு. உங்கள் {route} பயணம் எப்படி இருந்தது?",
            "te": "నమస్తే {name}, {operator} నుండి ఇది చిన్న automated feedback call. మీ {route} ప్రయాణం ఎలా ఉంది?",
        }
        template = templates.get(lang)
        if template:
            return template.format(name=name, operator=operator, route=route, bus=bus)
        return (
            f"Namaste {name}, {operator} ki taraf se ye short automated feedback call hai. "
            f"Aapki {route} journey kaisi rahi?"
        )

    def _closing_text(self) -> str:
        lang = self._speech_language().split("-", 1)[0]
        return CLOSING_LINES.get(lang, CLOSING_LINES["hi"])

    async def _speak_opening(self):
        # The opening establishes trust/context. Do not let an immediate "hello"
        # or noise burst clear it before the passenger has heard the purpose.
        self._opening_done.clear()
        try:
            await asyncio.sleep(0.3)  # small delay so the stream is fully established
            opening = self._opening_text()
            await self._speak_text(opening, self.generation)
            self.transcript.append({"speaker": "agent", "text": opening, "timestamp_ms": self._elapsed_ms()})
            if self.pacer:
                # Synthesis finishing is not playback finishing. Keep the opening
                # protected until the last frame has actually reached the phone.
                await self.pacer.drain()
        finally:
            self._opening_done.set()

    async def _close_tts(self):
        if self._tts:
            try:
                await self._tts.close()
            except Exception:
                pass
        self._tts = None
        self._tts_language = None

    async def _get_tts(self, language: str):
        if self._tts is not None and self._tts_language == language:
            return self._tts
        await self._close_tts()
        tts = self.tts_factory(language=language)
        await tts.connect()
        self._tts = tts
        self._tts_language = language
        return tts

    async def _speak_text(self, text: str, generation: int) -> bool:
        """Synthesize text and push frames through the pacer. Returns False if interrupted.

        Bulbul WebSockets are explicitly designed for many conversions on one
        connection. Reusing the per-call socket avoids opening several TTS
        connections for every passenger turn, which is essential at fleet scale.
        """
        async def one_sentence():
            yield text

        async with self._tts_lock:
            if generation != self.generation or self._stopped.is_set():
                return False
            try:
                tts = await self._get_tts(self._speech_language())
            except Exception as e:
                log.error("TTS connect failed: %s", e)
                return False

            try:
                async for pcm_chunk in tts.synthesize_stream(one_sentence()):
                    if generation != self.generation or self._stopped.is_set():
                        # Interrupted synthesis may still have audio queued vendor-side.
                        # Do not reuse that socket for the next utterance or stale
                        # audio can leak into it; close and reconnect on demand.
                        await self._close_tts()
                        return False
                    await self.pacer.push(pcm_chunk)
                return True
            except asyncio.CancelledError:
                await self._close_tts()
                raise
            except Exception as e:
                log.error("TTS stream error: %s", e)
                await self._close_tts()
                return False

    async def _debounced_response(self):
        """Wait out the endpointing debounce; cancel if passenger resumes."""
        try:
            await asyncio.sleep(ENDPOINTING_DEBOUNCE_S)
        except asyncio.CancelledError:
            return  # a newer final arrived; the replacement task will handle it
        if self._stopped.is_set():
            return
        opening_already_done = self._opening_done.is_set()
        try:
            await self._opening_done.wait()
            if not opening_already_done:
                # A caller who spoke during the opening may still be finishing
                # their sentence when the opening ends; apply one more debounce.
                await asyncio.sleep(ENDPOINTING_DEBOUNCE_S)
        except asyncio.CancelledError:
            return
        passenger_text = " ".join(self._pending_finals).strip()
        self._pending_finals.clear()
        if not passenger_text:
            return
        self.transcript.append({
            "speaker": "passenger", "text": passenger_text, "timestamp_ms": self._elapsed_ms(),
        })
        self._turns += 1
        if (self._turns > MAX_TURNS or self._elapsed_ms() >= self._closing_start_ms()
                or self._closing_start_ms() - self._elapsed_ms() <= 5_000):
            await self._say_goodbye()
            return
        if self._response_task and not self._response_task.done():
            self.generation += 1
            self._response_task.cancel()
            if self.pacer:
                await self.pacer.purge()
            await self._clear_audio()
        gen = self.generation
        self._response_task = asyncio.create_task(self._respond(passenger_text, gen))

    def _request_hangup(self):
        """Start vendor hangup immediately; independent of recording upload/finalization."""
        self._initiated_hangup = True
        if self._hangup_task is None or self._hangup_task.done():
            self._hangup_task = asyncio.create_task(self._hangup_call())

    async def _respond(self, passenger_text: str, generation: int):
        if is_uncertain_serious_driving_report(passenger_text):
            lang = self._speech_language().split("-", 1)[0]
            confirmation = SERIOUS_CONFIRMATION_LINES.get(lang, SERIOUS_CONFIRMATION_LINES["hi"])
            ok = await self._speak_text(confirmation, generation)
            if ok:
                self.transcript.append({
                    "speaker": "agent", "text": confirmation, "timestamp_ms": self._elapsed_ms(),
                })
            return

        agent_text_parts = []

        def record_agent_text():
            full = " ".join(agent_text_parts).strip()
            if full:
                self.transcript.append({
                    "speaker": "agent", "text": full, "timestamp_ms": self._elapsed_ms(),
                })
            return full

        try:
            chunks = sentence_chunks(
                self.transcript, self._system_prompt(),
                client_factory=self.llm_client_factory,
                session_id=self.call_job_id,
            )
            terminal_goodbye = False
            async for sentence in chunks:
                if generation != self.generation or self._stopped.is_set():
                    record_agent_text()  # preserve the interrupted context for extraction
                    return
                time_constrained = self._closing_start_ms() - self._elapsed_ms() <= 12_000
                if time_constrained and ("?" in sentence or "؟" in sentence):
                    # Near the mandatory hangup boundary, a new question cannot
                    # receive a useful answer; keep any acknowledgment but skip
                    # question sentences even if the model ignores the prompt.
                    break
                agent_text_parts.append(sentence)
                ok = await self._speak_text(sentence, generation)
                if not ok:
                    record_agent_text()
                    return
                if is_goodbye_text(sentence):
                    terminal_goodbye = True
                    # Natural model-generated farewells deserve the same protection
                    # as the canonical forced goodbye; a late passenger noise burst
                    # must not erase or duplicate the ending.
                    self._goodbye_started = True
                    break
            full = record_agent_text()
            if terminal_goodbye or (full and is_goodbye_text(full)):
                self._goodbye_started = True
                await self.pacer.drain()
                self._request_hangup()
                self._stopped.set()
            elif (not self._stopped.is_set() and not self._goodbye_started
                  and self._closing_start_ms() - self._elapsed_ms() <= 12_000):
                # Preserve any acknowledgment already queued, then append exactly
                # one canonical closing. This is deterministic even when the LLM
                # tries to ask another question near the vendor time limit.
                await self._say_goodbye()
        except asyncio.CancelledError:
            record_agent_text()
        except Exception as e:
            log.error("LLM response error for job %s: %s", self.call_job_id, e)

    async def _say_goodbye(self):
        if self._goodbye_started or self._stopped.is_set():
            return
        self._goodbye_started = True
        closing = self._closing_text()
        await self._speak_text(closing, self.generation)
        self.transcript.append({"speaker": "agent", "text": closing, "timestamp_ms": self._elapsed_ms()})
        if self.pacer:
            await self.pacer.drain()
        self._request_hangup()
        self._stopped.set()

    def _closing_start_ms(self) -> int:
        from ..config import settings
        return max(5_000, (settings.call_time_limit_seconds - CLOSING_BUFFER_SECONDS) * 1000)

    async def _time_limit_watchdog(self):
        try:
            remaining = max(0.0, (self._closing_start_ms() - self._elapsed_ms()) / 1000)
            await asyncio.sleep(remaining)
            if not self._stopped.is_set() and not self._goodbye_started:
                await self._force_goodbye()
        except asyncio.CancelledError:
            pass

    async def _force_goodbye(self):
        if self._stopped.is_set() or self._goodbye_started:
            return
        self.generation += 1
        if self._response_task and not self._response_task.done():
            self._response_task.cancel()
        if self._debounce_task and not self._debounce_task.done():
            self._debounce_task.cancel()
        self._pending_finals.clear()
        if self.pacer:
            await self.pacer.purge()
        await self._clear_audio()
        await self._say_goodbye()

    async def _hangup_call(self):
        """End a keepCallAlive stream call through Plivo REST after AI-initiated goodbye."""
        from ..config import settings
        if not (settings.plivo_auth_id and settings.plivo_auth_token and self.job and self.job.plivo_call_uuid):
            return
        url = (
            f"{settings.plivo_api_base}/Account/{settings.plivo_auth_id}"
            f"/Call/{self.job.plivo_call_uuid}/"
        )
        try:
            async with httpx.AsyncClient(
                auth=(settings.plivo_auth_id, settings.plivo_auth_token), timeout=10
            ) as client:
                resp = await client.delete(url)
            if resp.status_code >= 400 and resp.status_code not in (404, 412):
                log.warning("REST hangup for job %s returned %s", self.call_job_id, resp.status_code)
        except Exception as e:
            log.warning("REST hangup failed for job %s: %s", self.call_job_id, e)

    # ---------------- teardown ----------------

    def _elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started_at) * 1000)

    async def _finalize(self):
        if self._response_task and not self._response_task.done():
            self._response_task.cancel()
        if self.stt:
            await self.stt.close()
        await self._close_tts()
        if self.pacer:
            await self.pacer.stop()
        await self.recorder.stop()

        wav_bytes = self.recorder.encode_wav()
        ended_at = self.ended_at or time.monotonic()
        connected_seconds = int(ended_at - self.started_at)
        if self._hangup_task:
            try:
                await self._hangup_task
            except Exception as e:
                log.warning("immediate REST hangup failed for job %s: %s", self.call_job_id, e)
        key = f"recordings/{self.job.operator_id}/{self.call_job_id}.wav"
        try:
            await asyncio.to_thread(put_recording, key, wav_bytes)
        except Exception as e:
            log.error("recording upload failed for %s: %s", self.call_job_id, e)
            key = None

        from ..config import settings as cfg
        async with SessionLocal() as db:
            job = await db.get(CallJob, self.call_job_id)
            if job:
                job.connected_seconds = max(job.connected_seconds, connected_seconds)
                if connected_seconds > 0:
                    from ..workers.call_lifecycle import record_billed_usage
                    record_billed_usage(
                        job,
                        duration_seconds=connected_seconds,
                        call_uuid=job.plivo_call_uuid,
                    )
                job.recording_s3_key = key
                job.updated_at = datetime.now(timezone.utc)
                await db.commit()

        await save_transcript(self.call_job_id, self.transcript)

        # The stream is over, so telephony capacity/quota reservations can be
        # released idempotently even if the hangup callback is delayed or lost.
        if self.job:
            from ..workers.call_lifecycle import release_call_resources
            await release_call_resources(self.job)

        # trigger post-call extraction in-process; terminal retry/completion is
        # owned by the signed hangup callback, not by this media finalizer.
        if connected_seconds >= cfg.min_connected_seconds_for_review:
            from ..workers.extractor import run_extraction
            asyncio.create_task(run_extraction(self.call_job_id))

        try:
            await self.ws.close()
        except Exception:
            pass
        if self._initiated_hangup and self._hangup_task is None:
            await self._hangup_call()


async def handle_call_ws(ws: WebSocket, call_job_id: str):
    session = VoiceCallSession(ws, call_job_id)
    await session.run()
