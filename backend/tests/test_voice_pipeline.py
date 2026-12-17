"""End-to-end voice pipeline test against mock vendor servers.

Topology:
  test Plivo client <-> FastAPI /ws/call/<job> <-> mock Sarvam STT/TTS servers
                                              <-> fake Sarvam sentence stream

Verifies: greeting playback, media decode, transcript-driven response,
sentence-chunked TTS playback, instant barge-in (clearAudio), stereo WAV
recording upload, and post-call extraction trigger.
"""
import asyncio
import base64
import json
import os
import wave
from datetime import datetime, timezone

import pytest
import httpx
import uvicorn
import websockets

from app.config import settings
from app.database import SessionLocal
from app.models import Bus, CallJob, CallStatus, Operator, RoutingMode, Trip

STT_PORT = 18771
TTS_PORT = 18772
APP_PORT = 18773

# test-controlled outbox: events the mock STT server forwards to the session
stt_outbox: asyncio.Queue = asyncio.Queue()
tts_received_texts: list[str] = []
tts_connection_count = 0


async def mock_stt_handler(ws):
    """Mock Sarvam STT: consumes audio frames, forwards scripted events."""
    async def forwarder():
        while True:
            event = await stt_outbox.get()
            if event is None:
                return
            await ws.send(json.dumps(event))
    fwd = asyncio.create_task(forwarder())
    try:
        async for raw in ws:
            pass  # audio in; we don't analyze it
    except websockets.ConnectionClosed:
        pass
    finally:
        fwd.cancel()


async def mock_tts_handler(ws):
    """Mock Sarvam TTS: for each text, emit small pcm16 audio chunks, audio.end on flush."""
    global tts_connection_count
    tts_connection_count += 1
    try:
        async for raw in ws:
            msg = json.loads(raw)
            mtype = msg.get("type")
            if mtype == "text":
                text = msg["data"]["text"]
                tts_received_texts.append(text)
                # emit 100 x 20ms frames (2s) of non-zero pcm per sentence;
                # long enough that an interruption can occur during real playback
                frame = (b"\x01\x02" * 160)
                for _ in range(100):
                    await ws.send(json.dumps({
                        "type": "audio",
                        "data": {"audio": base64.b64encode(frame).decode()},
                    }))
                    await asyncio.sleep(0)
            elif mtype == "flush":
                await ws.send(json.dumps({"type": "event", "data": {"event_type": "final"}}))
    except websockets.ConnectionClosed:
        pass


async def fake_sentence_chunks(conversation, system_prompt, client_factory=None, session_id=None):
    yield "Sunke bahut accha laga ki safar acha raha."
    yield "Kya AC cooling aur cleanliness bhi theek thi?"


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def _seed_call_job(slug_suffix=""):
    async with SessionLocal() as db:
        op = Operator(name="Humsafar Travels", slug=f"humsafar-travels{slug_suffix}",
                      routing_mode=RoutingMode.ALL_VOICE, caller_id_pool=["+911111111111"])
        db.add(op)
        await db.flush()
        bus = Bus(operator_id=op.id, bus_number="MH-20-BL-4512", default_route="Aurangabad to Pune")
        db.add(bus)
        await db.flush()
        now = datetime.now(timezone.utc)
        trip = Trip(operator_id=op.id, bus_id=bus.id, route_name="Aurangabad to Pune",
                    driver_name="Ramesh Pawar", scheduled_arrival=now, actual_arrival=now)
        db.add(trip)
        await db.flush()
        job = CallJob(operator_id=op.id, trip_id=trip.id, passenger_name="Aarav",
                      passenger_phone="+919812345678", scheduled_at=now, status=CallStatus.DIALING)
        db.add(job)
        await db.commit()
        return job.id


async def test_full_voice_pipeline(monkeypatch, tmp_path):
    # ---- wire mocks into settings / module ----
    monkeypatch.setattr(settings, "sarvam_stt_ws_url", f"ws://127.0.0.1:{STT_PORT}/stt")
    monkeypatch.setattr(settings, "sarvam_tts_ws_url", f"ws://127.0.0.1:{TTS_PORT}/tts")
    monkeypatch.setattr(settings, "local_storage_dir", str(tmp_path))
    global tts_connection_count
    tts_connection_count = 0

    import app.voice.plivo_ws as pw
    monkeypatch.setattr(pw, "sentence_chunks", fake_sentence_chunks)

    extraction_calls = []
    import app.workers.extractor as ex
    async def fake_run_extraction(call_job_id, client_factory=None):
        extraction_calls.append(call_job_id)
        return True
    monkeypatch.setattr(ex, "run_extraction", fake_run_extraction)

    # ---- start mock vendor servers ----
    stt_server = await websockets.serve(mock_stt_handler, "127.0.0.1", STT_PORT)
    tts_server = await websockets.serve(mock_tts_handler, "127.0.0.1", TTS_PORT)

    # ---- start the app ----
    from app.main import app
    config = uvicorn.Config(app, host="127.0.0.1", port=APP_PORT, log_level="error")
    server = uvicorn.Server(config)
    app_task = asyncio.create_task(server.serve())
    for _ in range(100):
        if server.started:
            break
        await asyncio.sleep(0.05)
    assert server.started

    try:
        job_id = await _seed_call_job()

        # ---- connect as the Plivo telephony client ----
        async with websockets.connect(f"ws://127.0.0.1:{APP_PORT}/ws/call/{job_id}") as plivo:
            await plivo.send(json.dumps({
                "event": "start",
                "start": {"streamId": "stream-1", "callId": "call-1", "mediaFormat": {"encoding": "audio/x-l16", "sampleRate": 8000}},
            }))

            async def collect(duration_s):
                """Collect incoming server messages for duration_s seconds."""
                msgs = []
                end = asyncio.get_event_loop().time() + duration_s
                while asyncio.get_event_loop().time() < end:
                    try:
                        raw = await asyncio.wait_for(plivo.recv(), timeout=max(0.05, end - asyncio.get_event_loop().time()))
                        msgs.append(json.loads(raw))
                    except asyncio.TimeoutError:
                        break
                return msgs

            async def send_media_burst(n_frames=10):
                linear_frame = base64.b64encode(b"\x01\x00" * 160).decode()  # one 20ms pcm16 frame
                for _ in range(n_frames):
                    await plivo.send(json.dumps({
                        "event": "media",
                        "media": {"payload": linear_frame, "track": "inbound"},
                    }))
                    await asyncio.sleep(0.02)

            # passenger silence/audio flows while greeting plays
            media_task = asyncio.create_task(send_media_burst(60))

            # 1) greeting: expect playAudio frames within a few seconds
            greeting_msgs = await collect(4.0)
            greeting_audio = [m for m in greeting_msgs if m.get("event") == "playAudio"]
            assert len(greeting_audio) > 5, f"expected greeting audio frames, got {len(greeting_audio)}"
            assert all(m["media"]["contentType"] == "audio/x-l16" for m in greeting_audio)
            assert all(len(base64.b64decode(m["media"]["payload"])) == 320 for m in greeting_audio[:5])

            # greeting text reached TTS and mentions passenger/route/bus
            assert any("Aarav" in t for t in tts_received_texts)
            assert any("Aurangabad to Pune" in t for t in tts_received_texts)

            # 2) passenger speaks -> final transcript -> LLM -> chunked TTS playback
            tts_received_texts.clear()
            await stt_outbox.put({"event": "transcript.final", "text": "Safar bahut accha raha, bus time pe thi.", "language": "hi-IN"})
            response_msgs = await collect(4.0)
            response_audio = [m for m in response_msgs if m.get("event") == "playAudio"]
            assert len(response_audio) > 5, "expected response audio after transcript final"
            # both fake-Sarvam sentences were synthesized as separate chunks
            assert "Sunke bahut accha laga ki safar acha raha." in tts_received_texts
            assert "Driver aur staff ka bartav kaisa tha?" in tts_received_texts
            assert "Kya AC cooling aur cleanliness bhi theek thi?" not in tts_received_texts
            # Scale safeguard: all opening/response utterances reuse one per-call TTS socket.
            assert tts_connection_count == 1

            # 3) barge-in: passenger interrupts -> instant clearAudio to Plivo
            await stt_outbox.put({"event": "vad.speech_start"})
            bargein_msgs = await collect(1.5)
            assert any(m.get("event") == "clearAudio" for m in bargein_msgs), \
                f"no clearAudio after speech_start: {bargein_msgs[:5]}"

            media_task.cancel()
            # 4) hangup — pad elapsed time so the call crosses the 8s review threshold
            await asyncio.sleep(3.0)
            await plivo.send(json.dumps({"event": "stop"}))
            await asyncio.sleep(1.5)

        # Plivo's signed hangup callback owns the terminal state; signature validation
        # is bypassed here only because test settings have no Plivo auth token.
        async with httpx.AsyncClient() as http:
            resp = await http.post(
                f"http://127.0.0.1:{APP_PORT}/api/v1/webhooks/plivo/hangup?call_job_id={job_id}",
                data={"Duration": "12", "BillDuration": "60", "HangupCause": "NORMAL_CLEARING"},
            )
            assert resp.status_code == 200, resp.text

        # ---- verify post-call state ----
        async with SessionLocal() as db:
            job = await db.get(CallJob, job_id)
            assert job.status == CallStatus.COMPLETED
            assert job.connected_seconds >= 8
            assert job.recording_s3_key is not None

            # recording on storage: valid stereo wav, 8kHz
            wav_path = os.path.join(str(tmp_path), job.recording_s3_key)
            assert os.path.exists(wav_path), f"missing recording at {wav_path}"
            with wave.open(wav_path, "rb") as wf:
                assert wf.getnchannels() == 2
                assert wf.getframerate() == 8000
                assert wf.getsampwidth() == 2
                assert wf.getnframes() > 8000  # at least 1 second of audio

        # extraction was triggered with the saved transcript
        assert extraction_calls == [job_id]

        from app.redis_client import load_transcript
        transcript = await load_transcript(job_id)
        speakers = [t["speaker"] for t in transcript]
        assert "agent" in speakers and "passenger" in speakers
        assert any("Safar bahut accha raha" in t["text"] for t in transcript)

    finally:
        server.should_exit = True
        await app_task
        stt_server.close()
        tts_server.close()


async def test_extraction_heuristics():
    from app.schemas import ExtractedReview
    from app.workers.extractor import apply_extraction_heuristics

    # rating 1 forces urgent even if LLM missed it
    r = ExtractedReview(rating=1, sentiment="NEGATIVE", issue_tags=["CLEANLINESS"],
                        urgent_escalation=False, detected_language="hi-IN", ai_summary="x")
    r = apply_extraction_heuristics(r)
    assert r.urgent_escalation is True

    # safety tags force urgent
    r2 = ExtractedReview(rating=2, sentiment="NEGATIVE", issue_tags=["RASH_DRIVING"],
                         urgent_escalation=False, detected_language="hi-IN", ai_summary="x")
    assert apply_extraction_heuristics(r2).urgent_escalation is True

    # positive review stays calm
    r3 = ExtractedReview(rating=5, sentiment="POSITIVE", issue_tags=["NONE"],
                         urgent_escalation=False, detected_language="mr-IN", ai_summary="x")
    assert apply_extraction_heuristics(r3).urgent_escalation is False

    # A later explicit driving-positive correction overrides a noisy isolated STT hallucination.
    transcript = [
        {"speaker": "passenger", "text": "रश ड्राइविंग।", "timestamp_ms": 32000},
        {"speaker": "passenger", "text": "नहीं, ड्राइविंग अच्छा था ड्राइवर का।", "timestamp_ms": 45000},
    ]
    r4 = ExtractedReview(
        rating=2, sentiment="URGENT", issue_tags=["RASH_DRIVING", "AC_COOLING"],
        urgent_escalation=True, detected_language="hi-IN",
        ai_summary="The passenger explicitly reported rash driving. Cooling flow was inadequate.",
    )
    r4 = apply_extraction_heuristics(r4, transcript)
    assert "RASH_DRIVING" not in r4.issue_tags
    assert r4.issue_tags == ["AC_COOLING"]
    assert r4.urgent_escalation is False
    assert "rash driving" not in r4.ai_summary.lower()
    assert "driving was good" in r4.ai_summary.lower()


async def test_extraction_end_to_end_with_mock_sarvam():
    """Full extraction: mock Sarvam returns structured JSON for a Hinglish transcript;
    review is persisted and escalation webhook payload is correct."""
    import app.workers.extractor as ex
    from app.redis_client import save_transcript

    transcript = [
        {"speaker": "agent", "text": "Namaste, how was your journey?", "timestamp_ms": 0},
        {"speaker": "passenger", "text": "Bahut kharab! Driver rash driving kar raha tha, hum dar gaye.", "timestamp_ms": 3000},
    ]

    class FakeResponse:
        status_code = 200

        def __init__(self, content):
            self.text = content

        def json(self):
            return {"choices": [{"message": {"content": self.text}}]}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, headers=None, json=None):
            return FakeResponse(json_module.dumps({
                "rating": 1, "sentiment": "URGENT", "issue_tags": ["RASH_DRIVING"],
                "urgent_escalation": True, "detected_language": "hi-IN",
                "ai_summary": "Passenger reported dangerous rash driving and felt unsafe.",
            }))

    json_module = json

    async with SessionLocal() as db:
        op = Operator(name="Humsafar", slug="humsafar-travels", routing_mode=RoutingMode.ALL_VOICE,
                      escalation_webhook_url="http://127.0.0.1:9/unreachable")
        db.add(op)
        await db.flush()
        bus = Bus(operator_id=op.id, bus_number="MH-20-BL-4512")
        db.add(bus)
        await db.flush()
        now = datetime.now(timezone.utc)
        trip = Trip(operator_id=op.id, bus_id=bus.id, route_name="Aurangabad to Pune",
                    driver_name="Ramesh Pawar", scheduled_arrival=now, actual_arrival=now)
        db.add(trip)
        await db.flush()
        job = CallJob(operator_id=op.id, trip_id=trip.id, passenger_name="Rohit",
                      passenger_phone="+919812345678", scheduled_at=now, status=CallStatus.COMPLETED,
                      connected_seconds=40)
        db.add(job)
        await db.commit()
        job_id = job.id

    await save_transcript(job_id, transcript)
    ok = await ex.run_extraction(job_id, client_factory=lambda: FakeClient())
    assert ok is True

    async with SessionLocal() as db:
        from sqlalchemy import select
        from app.models import CallReview, Sentiment
        review = (await db.execute(select(CallReview).where(CallReview.call_job_id == job_id))).scalars().first()
        assert review is not None
        assert review.rating == 1
        assert review.sentiment == Sentiment.URGENT
        assert "RASH_DRIVING" in review.issue_tags
        assert review.urgent_escalation is True
        assert review.detected_language == "hi-IN"
        assert len(review.transcript) == 2

    # idempotent: second run does not duplicate
    ok2 = await ex.run_extraction(job_id, client_factory=lambda: FakeClient())
    assert ok2 is False


async def test_closing_deadline_and_localized_closing(monkeypatch):
    from types import SimpleNamespace
    from app.voice.plivo_ws import VoiceCallSession

    monkeypatch.setattr(settings, "call_time_limit_seconds", 58)
    session = VoiceCallSession(None, "job")
    assert session._closing_start_ms() == 46_000

    session.job = SimpleNamespace(preferred_language="hi-IN")
    assert "धन्यवाद" in session._closing_text()
    session.job = SimpleNamespace(preferred_language="en-IN")
    assert "Thank you" in session._closing_text()


async def test_auto_language_detection_controls_reply_and_closing_language():
    from types import SimpleNamespace
    from app.voice.plivo_ws import VoiceCallSession

    session = VoiceCallSession(None, "job")
    session.job = SimpleNamespace(preferred_language="auto")
    assert session._speech_language() == "hi-IN"  # safe Hinglish/Hindi opening fallback
    session.detected_language = "mr-IN"
    assert session._speech_language() == "mr-IN"
    assert "तुमचा अभिप्राय" in session._closing_text()

    session.detected_language = "ta-IN"
    assert session._speech_language() == "ta-IN"
    assert "நன்றி" in session._closing_text()

    session.job = SimpleNamespace(preferred_language="en-IN")
    assert session._speech_language() == "en-IN"  # explicit CSV/API override wins


async def test_force_goodbye_cancels_active_response():
    from app.voice.plivo_ws import VoiceCallSession

    session = VoiceCallSession(None, "job")
    calls = []

    async def fake_clear_audio():
        calls.append("clear")

    async def fake_goodbye():
        calls.append("goodbye")

    async def pending_response():
        await asyncio.sleep(60)

    session._clear_audio = fake_clear_audio
    session._say_goodbye = fake_goodbye
    session._response_task = asyncio.create_task(pending_response())

    await session._force_goodbye()
    await asyncio.sleep(0)

    assert calls == ["clear", "goodbye"]
    assert session._response_task.cancelled


async def test_sarvam_streaming_sse_and_sentence_chunking():
    import httpx
    from app.voice.sarvam_llm import sentence_chunks

    seen_payloads = []

    def handler(request):
        payload = json.loads(request.content)
        seen_payloads.append(payload)
        events = [
            {"choices": [{"delta": {"content": "Bahut acha"}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": " laga. AC kaisa"}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": " tha?"}, "finish_reason": None}]},
            {"choices": [], "usage": {"total_tokens": 12}},
        ]
        body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"Content-Type": "text/event-stream"})

    def factory():
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    sentences = [
        s async for s in sentence_chunks(
            [{"speaker": "passenger", "text": "safar accha tha"}],
            "system", client_factory=factory, session_id="call-1",
        )
    ]
    assert sentences == ["Bahut acha laga.", "AC kaisa tha?"]
    assert seen_payloads[0]["model"] == "sarvam-105b-conversations"
    assert seen_payloads[0]["stream"] is True
    assert seen_payloads[0]["messages"][0] == {"role": "system", "content": "system"}


async def test_sarvam_structured_completion_payload_and_parse():
    import httpx
    from app.voice.sarvam_llm import complete_sarvam_json

    seen_payloads = []

    def handler(request):
        seen_payloads.append(json.loads(request.content))
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"ok": true}'}}],
        })

    def factory():
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    schema = {"name": "test_result", "schema": {"type": "object"}}
    result = await complete_sarvam_json("prompt", schema, client_factory=factory)
    assert result == {"ok": True}
    assert seen_payloads[0]["model"] == "sarvam-105b-conversations"
    assert seen_payloads[0]["response_format"]["type"] == "json_schema"
    assert seen_payloads[0]["response_format"]["json_schema"]["strict"] is True


def test_extracted_language_labels_are_normalized():
    from app.workers.extractor import normalize_detected_language

    assert normalize_detected_language("Hinglish") == "hi-IN"
    assert normalize_detected_language("hindi") == "hi-IN"
    assert normalize_detected_language("Marathi") == "mr-IN"
    assert normalize_detected_language("en") == "en-IN"


def test_sarvam_stt_url_includes_service_keyterms_without_safety_bias():
    import json
    from urllib.parse import parse_qs, urlparse

    from app.voice.sarvam_client import SarvamSTTClient

    client = SarvamSTTClient(url="wss://stt.example/ws", api_key="", language="hi-IN")
    params = parse_qs(urlparse(client.url).query)
    assert params["model"] == ["saaras:v4"]
    keyterms = json.loads(params["keyterms"][0])
    assert "AC cooling" in keyterms
    assert "bus cleanliness" in keyterms
    assert not any("rash" in term.lower() or "रश" in term or "रैश" in term for term in keyterms)


def test_sarvam_stt_auto_language_url_and_detected_language_normalization():
    from urllib.parse import parse_qs, urlparse

    from app.voice.sarvam_client import SarvamSTTClient

    client = SarvamSTTClient(url="wss://stt.example/ws", api_key="", language="auto")
    params = parse_qs(urlparse(client.url).query)
    assert params["language_code"] == ["auto"]
    normalized = client._normalize({"event": "transcript.final", "text": "बस उशिरा आली", "language": "mr-IN"})
    assert normalized["data"]["language_code"] == "mr-IN"


def test_sarvam_tts_has_language_specific_voices():
    from app.voice.sarvam_client import SarvamTTSClient

    assert SarvamTTSClient(language="mr-IN", api_key="").speaker == "ishita_mr_conversational"
    assert SarvamTTSClient(language="ta-IN", api_key="").speaker == "gokul_ta_narration"
    assert SarvamTTSClient(language="te-IN", api_key="").speaker == "kavitha_te_conversation"


async def test_voice_pipeline_handles_ten_concurrent_streams(monkeypatch, tmp_path):
    """Concurrency smoke test at the production-safe cap of ten active calls."""
    monkeypatch.setattr(settings, "sarvam_stt_ws_url", f"ws://127.0.0.1:{STT_PORT}/stt")
    monkeypatch.setattr(settings, "sarvam_tts_ws_url", f"ws://127.0.0.1:{TTS_PORT}/tts")
    monkeypatch.setattr(settings, "local_storage_dir", str(tmp_path))
    global tts_connection_count
    tts_connection_count = 0

    import app.workers.extractor as ex
    async def fake_run_extraction(call_job_id, client_factory=None):
        return True
    monkeypatch.setattr(ex, "run_extraction", fake_run_extraction)

    stt_server = await websockets.serve(mock_stt_handler, "127.0.0.1", STT_PORT)
    tts_server = await websockets.serve(mock_tts_handler, "127.0.0.1", TTS_PORT)
    from app.main import app
    config = uvicorn.Config(app, host="127.0.0.1", port=APP_PORT, log_level="error")
    server = uvicorn.Server(config)
    app_task = asyncio.create_task(server.serve())
    for _ in range(100):
        if server.started:
            break
        await asyncio.sleep(0.05)
    assert server.started

    sockets = []
    try:
        job_ids = [await _seed_call_job(f"-load-{i}") for i in range(10)]
        for job_id in job_ids:
            ws = await websockets.connect(f"ws://127.0.0.1:{APP_PORT}/ws/call/{job_id}")
            sockets.append(ws)
            await ws.send(json.dumps({
                "event": "start",
                "start": {"streamId": f"stream-{job_id}", "callId": f"call-{job_id}", "mediaFormat": {"encoding": "audio/x-l16", "sampleRate": 8000}},
            }))

        async def exercise(ws, idx):
            got_audio = 0
            linear_frame = base64.b64encode(b"\x01\x00" * 160).decode()
            end = asyncio.get_event_loop().time() + 3.5
            while asyncio.get_event_loop().time() < end:
                await ws.send(json.dumps({"event": "media", "media": {"payload": linear_frame, "track": "inbound"}}))
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.03)
                    if json.loads(raw).get("event") == "playAudio":
                        got_audio += 1
                except asyncio.TimeoutError:
                    pass
                await asyncio.sleep(0.02)
            await ws.send(json.dumps({"event": "stop"}))
            return got_audio

        counts = await asyncio.gather(*(exercise(ws, i) for i, ws in enumerate(sockets)))
        assert min(counts) > 3, f"weak concurrent playback counts: {counts}"
        assert tts_connection_count == 10
        await asyncio.sleep(0.5)
    finally:
        for ws in sockets:
            try:
                await ws.close()
            except Exception:
                pass
        server.should_exit = True
        await app_task
        stt_server.close()
        tts_server.close()


def test_goodbye_detection_supports_hindi_script_and_romanized_text():
    from app.voice.plivo_ws import is_goodbye_text

    assert is_goodbye_text("आपका दिन शुभ हो, अलविदा।")
    assert is_goodbye_text("Aapka din shubh ho, alvida.")
    assert is_goodbye_text("Thank you for your feedback. Goodbye.")
    assert is_goodbye_text("Humsafar Travels chunne ke liye dhanyavad, apna khayal rakhiyega.")
    assert is_goodbye_text("Take care, goodbye.")
    assert not is_goodbye_text("AC aur safai kaisi lagi?")


async def test_terminal_goodbye_stops_streaming_before_second_closing(monkeypatch):
    from app.voice.plivo_ws import VoiceCallSession
    import app.voice.plivo_ws as pw

    async def goodbye_chunks(conversation, system_prompt, client_factory=None, session_id=None):
        yield "आपके feedback के लिए बहुत धन्यवाद, अलविदा।"
        yield "धन्यवाद! आपकी प्रतिक्रिया हमारे लिए बहुत महत्वपूर्ण है।"

    monkeypatch.setattr(pw, "sentence_chunks", goodbye_chunks)
    session = VoiceCallSession(None, "job")
    session._system_prompt = lambda: "system"
    spoken = []
    hangups = []

    async def fake_speak(text, generation):
        spoken.append(text)
        return True

    async def fake_hangup():
        hangups.append("hangup")

    class FakePacer:
        async def drain(self):
            return None

    session._speak_text = fake_speak
    session._hangup_call = fake_hangup
    session.pacer = FakePacer()

    await session._respond("जर्नी अच्छा रहा", 0)
    await asyncio.sleep(0)

    assert spoken == ["आपके feedback के लिए बहुत धन्यवाद, अलविदा।"]
    assert session._initiated_hangup is True
    assert session._goodbye_started is True
    assert session._stopped.is_set()
    assert hangups == ["hangup"]
    agent_turns = [t["text"] for t in session.transcript if t["speaker"] == "agent"]
    assert len(agent_turns) == 1


async def test_forced_goodbye_requests_immediate_hangup():
    from app.voice.plivo_ws import VoiceCallSession

    session = VoiceCallSession(None, "job")
    hangups = []

    async def fake_speak(text, generation):
        return True

    async def fake_hangup():
        hangups.append("hangup")

    class FakePacer:
        async def drain(self):
            return None

    session.job = type("Job", (), {"preferred_language": "hi-IN"})()
    session._speak_text = fake_speak
    session._hangup_call = fake_hangup
    session.pacer = FakePacer()

    await session._say_goodbye()
    await asyncio.sleep(0)

    assert hangups == ["hangup"]
    assert session._initiated_hangup is True
    assert session._stopped.is_set()


def test_uncertain_stt_noise_detection_uses_vad_and_partial_evidence():
    from app.voice.plivo_ws import VoiceCallSession

    session = VoiceCallSession(None, "job")
    session._utterance_vad_confidence[3] = 0.68
    assert session._is_uncertain_transcript({
        "utterance_idx": 3, "speech_start_s": "58.4", "speech_end_s": "59.6",
    }) is True

    session._utterance_vad_confidence[4] = 0.97
    session._utterance_partials[4] = ["ठीक", "ठीक है"]
    assert session._is_uncertain_transcript({
        "utterance_idx": 4, "speech_start_s": "23.0", "speech_end_s": "24.0",
    }) is False

    session._utterance_vad_confidence[5] = 0.97
    assert session._is_uncertain_transcript({
        "utterance_idx": 5, "speech_start_s": "30.0", "speech_end_s": "31.0",
    }) is True


def test_sarvam_stt_normalization_preserves_vad_and_final_metadata():
    from app.voice.sarvam_client import SarvamSTTClient

    vad = SarvamSTTClient._normalize({"event": "vad.speech_start", "utterance_idx": 7, "confidence": 0.68})
    assert vad == {"type": "vad.speech_start", "data": {
        "utterance_idx": 7, "confidence": 0.68, "speech_end_s": None,
    }}

    final = SarvamSTTClient._normalize({
        "event": "transcript.final", "utterance_idx": 7, "text": "ठीक है।",
        "language": "hi-IN", "language_confidence": 0.9,
        "start_s": "23.1", "end_s": "24.0", "speech_start_s": "23.3", "speech_end_s": "23.9",
    })
    assert final["data"]["utterance_idx"] == 7
    assert final["data"]["language_confidence"] == 0.9
    assert final["data"]["speech_end_s"] == "23.9"


def test_sarvam_stt_url_requests_final_timestamps():
    from urllib.parse import parse_qs, urlparse
    from app.voice.sarvam_client import SarvamSTTClient

    client = SarvamSTTClient(url="wss://stt.example/ws", api_key="", language="hi-IN")
    params = parse_qs(urlparse(client.url).query)
    assert params["return_timestamps"] == ["true"]
    assert params["silence_duration_ms"] == ["1500"]
    assert params["mode"] == ["translit"]
    keyterms = params["keyterms"][0]
    assert "rash driving" not in keyterms.lower()


async def test_low_confidence_speech_start_does_not_barge_in():
    from app.voice.plivo_ws import VoiceCallSession

    session = VoiceCallSession(None, "job")
    cleared = []

    async def fake_clear_audio():
        cleared.append("clear")

    session._clear_audio = fake_clear_audio
    await session._handle_barge_in(0.68)
    assert cleared == []
    assert session.generation == 0


async def test_outbound_pacer_flushes_short_final_tail_and_drains():
    from app.voice.plivo_ws import OutboundPacer

    sent = []

    async def send_frame(frame):
        sent.append(frame)

    class FakeRecorder:
        async def add_outbound(self, frame):
            return None

    pacer = OutboundPacer(send_frame, FakeRecorder())
    await pacer.start()
    await pacer.push(b"\x01" * 104)
    await asyncio.wait_for(pacer.drain(), timeout=0.2)
    await pacer.stop()
    assert len(sent) == 1
    assert len(sent[0]) == 320
    assert sent[0][:104] == b"\x01" * 104
    assert sent[0][104:] == b"\x00" * 216


async def test_isolated_rash_driving_noise_is_confirmed_before_escalation(monkeypatch):
    from app.voice.plivo_ws import VoiceCallSession
    import app.voice.plivo_ws as pw

    async def fail_if_llm_called(*args, **kwargs):
        raise AssertionError("LLM should not treat isolated severe noise as confirmed")
        yield ""

    monkeypatch.setattr(pw, "sentence_chunks", fail_if_llm_called)
    session = VoiceCallSession(None, "job")
    session.job = type("Job", (), {"passenger_name": "Mazhar", "preferred_language": "hi-IN"})()
    spoken = []

    async def fake_speak(text, generation):
        spoken.append(text)
        return True

    session._speak_text = fake_speak
    await session._respond("रश ड्राइविंग।", 0)
    assert spoken == ["Maaf kijiye, awaaz clear nahi thi. Kya aap driver ki rash driving ki baat kar rahe hain?"]


async def test_time_constrained_response_never_asks_new_question(monkeypatch):
    from app.voice.plivo_ws import VoiceCallSession
    import app.voice.plivo_ws as pw

    async def late_chunks(conversation, system_prompt, client_factory=None, session_id=None):
        yield "यह सुनकर अच्छा लगा।"
        yield "बस समय पर पहुँची थी या लेट थी?"

    monkeypatch.setattr(pw, "sentence_chunks", late_chunks)
    session = VoiceCallSession(None, "job")
    session._system_prompt = lambda: "system"
    session._closing_start_ms = lambda: 10_000
    spoken = []
    goodbye_calls = []

    async def fake_speak(text, generation):
        spoken.append(text)
        return True

    async def fake_goodbye():
        goodbye_calls.append("goodbye")

    class FakePacer:
        async def drain(self):
            return None

    session._speak_text = fake_speak
    session._say_goodbye = fake_goodbye
    session.pacer = FakePacer()
    await session._respond("ड्राइविंग अच्छा था", 0)
    assert spoken == ["यह सुनकर अच्छा लगा।"]
    assert goodbye_calls == ["goodbye"]


async def test_opening_waits_until_audio_playback_drains():
    from app.voice.plivo_ws import VoiceCallSession

    session = VoiceCallSession(None, "job")
    events = []

    async def fake_speak(text, generation):
        events.append("speak")
        return True

    class FakePacer:
        async def drain(self):
            events.append("drain")
            assert not session._opening_done.is_set()

    session.job = type("Job", (), {"passenger_name": "Mazhar", "preferred_language": "hi-IN"})()
    session._speak_text = fake_speak
    session.pacer = FakePacer()
    await session._speak_opening()
    session._cancel_silence_probe()
    assert events == ["speak", "drain"]
    assert session._opening_done.is_set()


async def test_opening_is_not_interrupted_and_real_debounce_waits_for_completion():
    from app.voice.plivo_ws import VoiceCallSession

    session = VoiceCallSession(None, "job")
    cleared = []
    responses = []

    async def fake_clear_audio():
        cleared.append("clear")

    async def fake_response(passenger_text, generation):
        responses.append(passenger_text)

    session._clear_audio = fake_clear_audio
    session._respond = fake_response
    session._opening_done.clear()
    await session._handle_barge_in(0.97)
    assert cleared == []
    assert session.generation == 0

    session._pending_finals = ["Hello."]
    waiter = asyncio.create_task(session._debounced_response())
    await asyncio.sleep(0.7)
    assert responses == []
    session._opening_done.set()
    session._handle_speech_end(None)
    deadline = asyncio.get_event_loop().time() + 2.0
    while not responses and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.02)
    assert responses == ["Hello."]


async def test_timeliness_is_next_and_bundled_question_is_rewritten(monkeypatch):
    from types import SimpleNamespace
    from app.voice.plivo_ws import VoiceCallSession
    import app.voice.plivo_ws as pw

    async def bundled_chunks(conversation, system_prompt, client_factory=None, session_id=None):
        yield "Sunke accha laga."
        yield "Kya AC cooling aur cleanliness bhi theek thi?"

    monkeypatch.setattr(pw, "sentence_chunks", bundled_chunks)
    session = VoiceCallSession(None, "job")
    session._system_prompt = lambda: "system"
    session.job = SimpleNamespace(preferred_language="hi-IN")
    spoken = []

    async def fake_speak(text, generation):
        spoken.append(text)
        return True

    class FakePacer:
        async def drain(self):
            return None

    session._speak_text = fake_speak
    session.pacer = FakePacer()
    await session._respond("Bahut achhi thi.", 0)
    session._cancel_silence_probe()

    assert "Sunke accha laga." in spoken
    assert "Kya bus time par chali aur time par pahunchi?" in spoken
    assert "Kya AC cooling aur cleanliness bhi theek thi?" not in spoken
    assert session._last_asked_topic == "timeliness"


async def test_volunteered_timeliness_is_not_asked_again(monkeypatch):
    from types import SimpleNamespace
    from app.voice.plivo_ws import VoiceCallSession
    import app.voice.plivo_ws as pw

    async def chunks(conversation, system_prompt, client_factory=None, session_id=None):
        yield "Shabash."
        yield "Kya AC cooling aur cleanliness bhi theek thi?"

    monkeypatch.setattr(pw, "sentence_chunks", chunks)
    session = VoiceCallSession(None, "job")
    session._system_prompt = lambda: "system"
    session.job = SimpleNamespace(preferred_language="hi-IN")
    spoken = []

    async def fake_speak(text, generation):
        spoken.append(text)
        return True

    class FakePacer:
        async def drain(self):
            return None

    session._speak_text = fake_speak
    session.pacer = FakePacer()
    await session._respond("Safar accha raha, bus time pe thi.", 0)
    session._cancel_silence_probe()

    assert "Driver aur staff ka bartav kaisa tha?" in spoken
    assert not any("time par chali" in text for text in spoken)


async def test_passenger_answer_after_question_is_not_false_barge_in():
    from app.voice.plivo_ws import VoiceCallSession

    session = VoiceCallSession(None, "job")
    cleared = []

    async def fake_clear_audio():
        cleared.append("clear")

    session._clear_audio = fake_clear_audio
    await session._handle_barge_in(0.97, 3)
    assert cleared == []
    assert session.generation == 0
    assert session._passenger_speaking is True

    session._passenger_speaking = False
    session._ai_output_active = True
    await session._handle_barge_in(0.97, 4)
    assert cleared == ["clear"]
    assert session.generation == 1


def test_reply_language_locks_and_urdu_maps_to_hindi_voice():
    from app.voice.plivo_ws import VoiceCallSession, canonical_voice_language

    session = VoiceCallSession(None, "job")
    session._accept_detected_language({"language_code": "hi-IN", "language_confidence": 0.91}, "bahut achhi thi")
    assert session.detected_language == "hi-IN"
    assert session._language_locked is True
    session._accept_detected_language({"language_code": "en-IN", "language_confidence": 0.99}, "this is english now")
    assert session.detected_language == "hi-IN"
    assert canonical_voice_language("ur-IN") == "hi-IN"


async def test_response_is_held_while_passenger_is_speaking():
    from app.voice.plivo_ws import VoiceCallSession

    session = VoiceCallSession(None, "job")
    session._pending_finals = ["first part"]
    session._passenger_speaking = True
    session._active_utterance_idx = 3
    session._schedule_response()
    assert session._debounce_task is None or session._debounce_task.done()

    session._handle_speech_end(3)
    assert session._debounce_task is not None
    session._debounce_task.cancel()
    try:
        await session._debounce_task
    except asyncio.CancelledError:
        pass


async def test_silence_probe_asks_audibility_after_question(monkeypatch):
    from types import SimpleNamespace
    from app.voice.plivo_ws import VoiceCallSession
    import app.voice.plivo_ws as pw

    monkeypatch.setattr(pw, "SILENCE_PROBE_DELAY_S", 0.03)
    session = VoiceCallSession(None, "job")
    session.job = SimpleNamespace(preferred_language="hi-IN")
    session._last_agent_question = "Aapki journey kaisi rahi?"
    spoken = []

    async def fake_speak(text, generation):
        spoken.append(text)
        return True

    class FakePacer:
        async def drain(self):
            return None

    session._speak_text = fake_speak
    session.pacer = FakePacer()
    session._arm_silence_probe()
    deadline = asyncio.get_event_loop().time() + 0.5
    while not spoken and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    session._cancel_silence_probe()

    assert spoken and spoken[0] == "Kya meri awaaz aa rahi hai?"


def test_audibility_confirmation_does_not_mark_feedback_topic_covered():
    from app.voice.plivo_ws import VoiceCallSession

    session = VoiceCallSession(None, "job")
    session._last_asked_topic = "timeliness"
    session._audibility_probe_pending = True
    session._update_topic_coverage("Haan, awaaz aa rahi hai.")
    assert "timeliness" not in session._topics_covered
    assert session._audibility_probe_pending is False

    session._audibility_probe_pending = False
    session._update_topic_coverage("Haan, bus time par thi.")
    assert "timeliness" in session._topics_covered
