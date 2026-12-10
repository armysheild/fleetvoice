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

- **Signup** (`/login` -> "New operator") provisions a tenant with **50 free trial minutes** and an OWNER account. No shared data ever crosses tenants — every query is scoped to the JWT's `operator_id`.
- **Roles**: `OWNER` (billing + invites + settings), `SUPERVISOR` (operations, test calls), `VIEWER` (read-only analytics).
- **Prepaid minute packs**: TRIAL (50 min, free) -> STARTER (500 min, Rs 1,600) -> GROWTH (2,500 min, Rs 8,000) -> ENTERPRISE (10,000 min, Rs 32,000), equivalent to Rs 3.20 per connected minute. Purchases run through Razorpay checkout with server-side verification; credits never expire, unanswered calls do not consume credit, and dialing pauses when the prepaid balance is exhausted.
- **Demo tenant**: `demo@humsafar.in` / `demo1234` (seeded Humsafar Travels data).

### Security posture
- PBKDF2-SHA256 (260k iterations) password hashing, HS256 JWT sessions (72h)
- Plivo webhooks and audio-stream WebSocket upgrades verified with Plivo V3 signatures (`X-Plivo-Signature-V3`); production rejects unsigned/invalid callbacks
- Razorpay checkout verification validates signature plus server-fetched captured amount/currency/order/tenant; webhook signatures are mandatory and payments are replay-protected
- Tenant isolation enforced at the dependency-injection layer, not by convention
- Passenger recordings are private: expiring S3 presigned URLs or HMAC-signed local media URLs

## Quick start (Docker Compose)

```bash
cp .env.example .env   # fill in PLIVO_AUTH_ID/TOKEN, SARVAM_API_KEY, GEMINI_API_KEY, JWT_SECRET
docker compose up --build -d     # the migrate service runs Alembic automatically
docker compose exec backend python -m app.seed   # optional demo data; disabled in production
```

Dashboard: http://localhost:3000 · API: http://localhost:8000/docs · recordings use a private shared local volume by default (external S3 is optional)

> **Note**: `PUBLIC_BASE_URL` must be publicly reachable for real Plivo calls (use `ngrok http 8000` in dev). Without vendor keys the platform runs fully but vendor integrations simply won't connect — all tests run against in-process mock vendor servers.

## Local dev (no docker)

```bash
cd backend
pip install -e ".[dev]"  # or: pip install fastapi uvicorn sqlalchemy aiosqlite ...
alembic upgrade head                # schema migrations are mandatory
python -m pytest tests/ -q          # codec, TRAI windows, pacing, security, billing, full mocked call flow
python -m app.seed                  # optional demo data in sqlite + local disk storage
FLEETVOICE_WORKER=1 uvicorn app.main:app --reload  # API + local dialer/extractor on :8000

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
| `GET/PATCH /api/v1/operators/me` | tenant settings |
| `WS /ws/call/{call_job_id}` | bidirectional telephony audio stream |

## TRAI compliance design
- Calls only placed 09:00–21:00 IST; anything outside is deferred to 09:15 IST.
- Service/feedback calls only — the system prompt explicitly forbids any promotional content.
- Hard 65-second per-call time cap enforced at the telephony layer.
- CPS and concurrency caps per operator prevent carrier spam-flagging.

## Repository layout

See `backend/app/` (FastAPI, SQLAlchemy, voice pipeline, workers) and `frontend/src/` (Next.js App Router dashboard). Tests in `backend/tests/` run entirely against in-process mock Plivo/Sarvam/Gemini servers — no vendor keys needed for CI.

## Production configuration checklist

1. Set `ENVIRONMENT=production`, a strong `JWT_SECRET`, HTTPS `PUBLIC_BASE_URL`, exact frontend origins in `CORS_ALLOWED_ORIGINS`, PostgreSQL `DATABASE_URL`, and shared Redis. Production startup fails fast if core Plivo/Sarvam/Gemini configuration is missing or SQLite is selected.
2. Provision real Plivo caller-ID numbers and put them in **Settings → Caller ID Pool**. The Plivo account API can authenticate even when no numbers are rented, but outbound calls require at least one number.
3. Expose only the backend/frontend through a TLS reverse proxy. Compose binds PostgreSQL and Redis to localhost; do not publish them publicly. Recordings are stored in the private compose volume by default, or configure external private S3 with `S3_ENDPOINT_URL` and related settings.
4. Configure Razorpay webhooks for `payment.captured`, `order.paid`, and `payment.failed` at `POST /api/v1/billing/webhook` with `RAZORPAY_WEBHOOK_SECRET`. Each captured order credits the purchased prepaid minute pack once; repeat purchases add more minutes without overwriting unused balance.
5. Hybrid WhatsApp mode requires a Meta Cloud API access token, phone-number id, app secret, verify token, and an approved template. The current sender supplies four body parameters in this order: passenger first name, operator name, route, bus number; the template should ask the passenger to reply with a 1–5 rating. Replies are signature-verified. If no reply arrives within `WHATSAPP_RESPONSE_TIMEOUT_MINUTES` (default 120), the passenger falls back to voice. Replies that cannot be uniquely attributed to one tenant/job are ignored rather than risking cross-tenant mutation.
6. Urgent escalation webhooks are signed. Receivers should verify `X-FleetVoice-Signature` as hex HMAC-SHA256 of `timestamp + "." + raw_body` using the tenant secret displayed in Settings, and reject old timestamps.
7. Minutes are enforced before dialing using short-lived maximum-call reservations (default 90 seconds: the 65-second hard call cap rounded to India's 30/30 pulse), then settled from actual billed duration. This prevents concurrent calls from overshooting prepaid credit.
