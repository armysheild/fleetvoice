# FleetVoice AI — Post-Journey Outbound AI Call Center

Multi-tenant outbound AI voice feedback platform for Indian intercity bus operators (demo tenant: **Humsafar Travels**). Ingests post-trip passenger manifests, schedules paced outbound voice calls after bus arrival within TRAI commercial hours, conducts real-time multilingual conversations (Hindi / Marathi / English / Hinglish) over telephony WebSockets, records dual-channel stereo audio, extracts structured complaint intelligence with Gemini, fires urgent escalation webhooks, and serves a Next.js fleet analytics dashboard.

## Architecture

```
manifest CSV/JSON ──► scheduler (45min post-arrival, TRAI 09:00–21:00 IST window)
                           │
                           ▼
              Redis CPS rate-limited dialer ──► Plivo outbound call
                           │                        │
                           │                        ▼
                           │         bidirectional WebSocket /ws/call/<job>
                           │           ┌──────────────────────────────┐
                           │           │ μ-law◄►PCM codec             │
                           │           │ Sarvam streaming STT         │
                           │           │ instant barge-in (clearAudio)│
                           │           │ Gemini sentence-chunked LLM  │
                           │           │ Sarvam streaming TTS         │
                           │           │ 20ms paced outbound audio    │
                           │           │ stereo WAV recorder          │
                           │           └──────────────────────────────┘
                           │                        │
                           ▼                        ▼
                     retry logic            Gemini structured extraction
                     (+2h, TRAI-clamped)    ──► call_reviews ──► urgent webhook
                                                           │
                                                           ▼
                                              Next.js analytics dashboard
```

### Latency design notes
- **Sentence-chunked TTS**: Gemini streams tokens; each complete sentence (`. ? ! ।`) is immediately pushed to Sarvam streaming TTS — passengers hear the response start in well under a second rather than waiting for the full LLM completion.
- **Instant barge-in**: on `vad.speech_start`, the running TTS task is cancelled, the outbound pacer buffer is purged, and `clearAudio` is sent to Plivo. A generation counter invalidates any in-flight stale audio frames so old audio can never leak through after an interruption.
- **Endpointing debounce**: consecutive `transcript.final` events within 600ms are merged into a single passenger turn — passengers pausing mid-sentence in Hindi don't get talked over.
- **Outbound pacer**: audio leaves at strict realtime 20ms/frame regardless of TTS speed, keeping Plivo's jitter buffer shallow and barge-in responsive.
- **Stereo recording clock**: a strict 20ms timer drains inbound/outbound jitter buffers into sample-aligned Left (passenger) / Right (agent) channels, zero-padding underflows — network jitter cannot desync the channels.

## SaaS tenancy model

FleetVoice is a **multi-tenant SaaS**. Every operator (bus fleet company) is an isolated tenant:

- **Signup** (`/login` -> "New operator") provisions a tenant on the free **TRIAL plan (200 minutes)** with an OWNER account. No shared data ever crosses tenants — every query is scoped to the JWT's `operator_id`.
- **Roles**: `OWNER` (billing + invites + settings), `SUPERVISOR` (operations, test calls), `VIEWER` (read-only analytics).
- **Plans**: TRIAL (200 min, free) -> STARTER (5,000 min, Rs 4,999/mo) -> GROWTH (20,000 min, Rs 14,999/mo) -> ENTERPRISE (100,000 min). Upgrades run through Razorpay checkout with server-side signature verification; quota enforcement pauses dialing when plan minutes are exhausted and resumes instantly on upgrade.
- **Demo tenant**: `demo@humsafar.in` / `demo1234` (seeded Humsafar Travels data).

### Security posture
- PBKDF2-SHA256 (260k iterations) password hashing, HS256 JWT sessions (72h)
- Plivo webhooks verified with `X-Plivo-Signature-V2` HMAC when auth token is configured
- Razorpay payment verification (`order_id|payment_id` HMAC) + webhook signature verification
- Tenant isolation enforced at the dependency-injection layer, not by convention

## Quick start (Docker Compose)

```bash
cp .env.example .env   # fill in PLIVO_AUTH_ID/TOKEN, SARVAM_API_KEY, GEMINI_API_KEY
docker compose up --build -d
docker compose exec backend alembic upgrade head
docker compose exec backend python -m app.seed
docker compose exec backend pytest -v
```

Dashboard: http://localhost:3000 · API: http://localhost:8000/docs · MinIO console: http://localhost:9001

> **Note**: `PUBLIC_BASE_URL` must be publicly reachable for real Plivo calls (use `ngrok http 8000` in dev). Without vendor keys the platform runs fully but vendor integrations simply won't connect — all tests run against in-process mock vendor servers.

## Local dev (no docker)

```bash
cd backend
pip install -e ".[dev]"  # or: pip install fastapi uvicorn sqlalchemy aiosqlite ...
python -m pytest tests/ -v          # 19 tests: codec, TRAI windows, CPS pacing, full mocked call flow
python -m app.seed                  # seeds into sqlite + local disk storage
uvicorn app.main:app --reload       # API on :8000

cd frontend
npm install && npm run dev          # dashboard on :3000
```

## API surface

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/manifests/upload-csv` | multipart CSV trip+passenger ingestion |
| `POST /api/v1/manifests/ingest` | JSON manifest ingestion |
| `GET /api/v1/calls` / `GET /api/v1/calls/reviews` | call jobs & extracted reviews (filterable) |
| `GET /api/v1/calls/queue-status` | live queue counters |
| `POST /api/v1/calls/test-call` | immediate live test call to a supervisor phone |
| `GET /api/v1/analytics/overview` / `trends` / `issue-tags` / `fleet-leaderboard` | metrics |
| `POST /api/v1/webhooks/plivo/answer` | Plivo answer XML → bidirectional stream |
| `POST /api/v1/webhooks/plivo/hangup` | hangup callback + retry logic |
| `POST /api/v1/webhooks/whatsapp/reply` | hybrid-mode rating replies |
| `GET/PATCH /api/v1/operators/{slug}` | tenant settings |
| `WS /ws/call/{call_job_id}` | bidirectional telephony audio stream |

## TRAI compliance design
- Calls only placed 09:00–21:00 IST; anything outside is deferred to 09:15 IST.
- Service/feedback calls only — the system prompt explicitly forbids any promotional content.
- Hard 65-second per-call time cap enforced at the telephony layer.
- CPS and concurrency caps per operator prevent carrier spam-flagging.

## Repository layout

See `backend/app/` (FastAPI, SQLAlchemy, voice pipeline, workers) and `frontend/src/` (Next.js App Router dashboard). Tests in `backend/tests/` run entirely against in-process mock Plivo/Sarvam/Gemini servers — no vendor keys needed for CI.
