"""Bidirectional Plivo WebSocket call handler.

Owns the full low-latency turn loop:
  Plivo media (mulaw 8k) -> decode -> Sarvam STT -> transcripts -> Gemini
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
import time
from datetime import datetime, timezone
from typing import Optional

from fastapi import WebSocket

from ..database import SessionLocal
from ..models import Bus, CallJob, CallStatus, Operator, Trip
from ..redis_client import save_transcript
from ..storage import put_recording
from .codec import mulaw_to_pcm16, pcm16_to_mulaw
from .gemini_stream import build_system_prompt, sentence_chunks
from .recorder import BYTES_PER_FRAME, StereoRecorder
from .sarvam_client import SarvamSTTClient, SarvamTTSClient

log = logging.getLogger(__name__)

ENDPOINTING_DEBOUNCE_S = 0.6
MAX_TURNS = 14  # hard cap on conversation length to respect the 65s call limit

GOODBYE_MARKERS = ("bye", "alvida", "dhanyavaad", "thank you", "thanks", "नमस्ते धन्यवाद")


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
                else:
                    frame = None
            if frame is not None:
                await self._recorder.add_outbound(frame)
                await self._send_frame(pcm16_to_mulaw(frame))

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
                 gemini_client_factory=None):
        self.ws = ws
        self.call_job_id = call_job_id
        self.stt_factory = stt_factory
        self.tts_factory = tts_factory
        self.gemini_client_factory = gemini_client_factory

        self.stream_id: Optional[str] = None
        self.generation = 0
        self.transcript: list[dict] = []
        self.started_at = time.monotonic()
        self.recorder = StereoRecorder()
        self.pacer: Optional[OutboundPacer] = None
        self.stt: Optional[SarvamSTTClient] = None

        self._response_task: Optional[asyncio.Task] = None
        self._debounce_task: Optional[asyncio.Task] = None
        self._pending_finals: list[str] = []
        self._stopped = asyncio.Event()
        self._passenger_speaking = False
        self._turns = 0

        self.job: Optional[CallJob] = None
        self.operator: Optional[Operator] = None
        self.trip: Optional[Trip] = None
        self.bus: Optional[Bus] = None

    # ---------------- plumbing ----------------

    async def _send_json(self, payload: dict):
        try:
            await self.ws.send_text(json.dumps(payload))
        except Exception:
            pass

    async def _send_audio_frame(self, mulaw_frame: bytes):
        await self._send_json({
            "event": "playAudio",
            "media": {
                "payload": base64.b64encode(mulaw_frame).decode("ascii"),
                "contentType": "audio/x-mulaw",
                "sampleRate": 8000,
            },
        })

    async def _clear_audio(self):
        await self._send_json({"event": "clearAudio", "streamId": self.stream_id or ""})

    # ---------------- lifecycle ----------------

    async def run(self):
        await self.ws.accept()
        await self._load_context()
        await self.recorder.start()
        self.pacer = OutboundPacer(self._send_audio_frame, self.recorder)
        await self.pacer.start()

        tasks = []
        try:
            self.stt = self.stt_factory(language=self.job.preferred_language)
            try:
                await self.stt.connect()
            except Exception as e:
                log.error("STT connect failed for job %s: %s", self.call_job_id, e)
                return

            tasks = [
                asyncio.create_task(self._plivo_rx_loop()),
                asyncio.create_task(self._stt_event_loop()),
            ]
            await self._stopped.wait()
        finally:
            for t in tasks:
                t.cancel()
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
        try:
            async for raw in self.ws.iter_text():
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                event = msg.get("event")
                if event == "start":
                    self.stream_id = msg.get("start", {}).get("streamId") or msg.get("streamId")
                    asyncio.create_task(self._speak_opening())
                elif event == "media":
                    payload = msg.get("media", {}).get("payload", "")
                    if payload:
                        mulaw_bytes = base64.b64decode(payload)
                        pcm = mulaw_to_pcm16(mulaw_bytes)
                        await self.recorder.add_inbound(pcm)
                        if self.stt:
                            await self.stt.send_audio(mulaw_bytes)
                elif event == "stop":
                    self._stopped.set()
                    return
        except Exception:
            pass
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
            if mtype == "vad.speech_start":
                await self._handle_barge_in()
            elif mtype == "transcript.final":
                text = (msg.get("data") or {}).get("transcript", "").strip()
                if text:
                    # merge consecutive finals: a passenger's pause should not
                    # split one utterance into two agent turns
                    self._pending_finals.append(text)
                    if self._debounce_task and not self._debounce_task.done():
                        self._debounce_task.cancel()
                    self._debounce_task = asyncio.create_task(self._debounced_response())

    # ---------------- barge-in ----------------

    async def _handle_barge_in(self):
        self._passenger_speaking = True
        self.generation += 1  # invalidate all in-flight playback
        if self._response_task and not self._response_task.done():
            self._response_task.cancel()
        if self.pacer:
            await self.pacer.purge()
        await self._clear_audio()

    # ---------------- speaking ----------------

    def _system_prompt(self) -> str:
        return build_system_prompt(
            operator_name=self.operator.name if self.operator else "the bus operator",
            passenger_name=self.job.passenger_name,
            route_name=self.trip.route_name if self.trip else "bus",
            bus_number=self.bus.bus_number if self.bus else "",
            driver_name=self.trip.driver_name if self.trip else "",
        )

    async def _speak_opening(self):
        # small delay so the stream is fully established
        await asyncio.sleep(0.3)
        opening = (
            f"Namaste {self.job.passenger_name}, this is an automated feedback call from "
            f"{self.operator.name if self.operator else 'your bus operator'} regarding your "
            f"{self.trip.route_name if self.trip else ''} journey on bus "
            f"{self.bus.bus_number if self.bus else ''}. How was your overall travel experience?"
        )
        await self._speak_text(opening, self.generation)
        self.transcript.append({"speaker": "agent", "text": opening, "timestamp_ms": self._elapsed_ms()})

    async def _speak_text(self, text: str, generation: int) -> bool:
        """Synthesize text and push frames through the pacer. Returns False if interrupted."""
        tts = self.tts_factory(language=self.job.preferred_language)
        try:
            await tts.connect()
        except Exception as e:
            log.error("TTS connect failed: %s", e)
            return False

        async def one_sentence():
            yield text

        try:
            async for pcm_chunk in tts.synthesize_stream(one_sentence()):
                if generation != self.generation or self._stopped.is_set():
                    return False
                await self.pacer.push(pcm_chunk)
            return True
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error("TTS stream error: %s", e)
            return False
        finally:
            await tts.close()

    async def _debounced_response(self):
        """Wait out the endpointing debounce; cancel if passenger resumes."""
        try:
            await asyncio.sleep(ENDPOINTING_DEBOUNCE_S)
        except asyncio.CancelledError:
            return  # a newer final arrived; the replacement task will handle it
        if self._stopped.is_set():
            return
        passenger_text = " ".join(self._pending_finals).strip()
        self._pending_finals.clear()
        if not passenger_text:
            return
        self.transcript.append({
            "speaker": "passenger", "text": passenger_text, "timestamp_ms": self._elapsed_ms(),
        })
        self._turns += 1
        if self._turns > MAX_TURNS or self._elapsed_ms() > 55_000:
            await self._say_goodbye()
            return
        gen = self.generation
        self._response_task = asyncio.create_task(self._respond(passenger_text, gen))

    async def _respond(self, passenger_text: str, generation: int):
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
                client_factory=self.gemini_client_factory,
            )
            async for sentence in chunks:
                if generation != self.generation or self._stopped.is_set():
                    record_agent_text()  # preserve the interrupted context for extraction
                    return
                agent_text_parts.append(sentence)
                ok = await self._speak_text(sentence, generation)
                if not ok:
                    record_agent_text()
                    return
            full = record_agent_text()
            if full and any(m in full.lower() for m in GOODBYE_MARKERS):
                await self.pacer.drain()
                self._stopped.set()
        except asyncio.CancelledError:
            record_agent_text()
        except Exception as e:
            log.error("LLM response error for job %s: %s", self.call_job_id, e)

    async def _say_goodbye(self):
        closing = "Thank you so much for your valuable feedback. Have a great day ahead, goodbye!"
        await self._speak_text(closing, self.generation)
        self.transcript.append({"speaker": "agent", "text": closing, "timestamp_ms": self._elapsed_ms()})
        if self.pacer:
            await self.pacer.drain()
        self._stopped.set()

    # ---------------- teardown ----------------

    def _elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started_at) * 1000)

    async def _finalize(self):
        if self._response_task and not self._response_task.done():
            self._response_task.cancel()
        if self.stt:
            await self.stt.close()
        if self.pacer:
            await self.pacer.stop()
        await self.recorder.stop()

        wav_bytes = self.recorder.encode_wav()
        connected_seconds = int(time.monotonic() - self.started_at)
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


async def handle_call_ws(ws: WebSocket, call_job_id: str):
    session = VoiceCallSession(ws, call_job_id)
    await session.run()
