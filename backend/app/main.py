import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import settings
from .plivo_security import consume_plivo_stream_ticket, verify_plivo_ws_upgrade
from .storage import get_recording_bytes, verify_media_signature

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger(__name__)

WORKER_ENABLED = os.environ.get("FLEETVOICE_WORKER", "0") == "1"


def validate_production_config():
    """Fail fast on unsafe/incomplete production configuration."""
    if settings.environment != "production":
        return
    missing = []
    for name in ("plivo_auth_id", "plivo_auth_token", "sarvam_api_key", "gemini_api_key"):
        if not getattr(settings, name):
            missing.append(name.upper())
    if missing:
        raise RuntimeError(f"missing required production vendor configuration: {', '.join(missing)}")
    if not settings.public_base_url.startswith("https://"):
        raise RuntimeError("PUBLIC_BASE_URL must use HTTPS when ENVIRONMENT=production")
    if settings.database_url.startswith("sqlite"):
        raise RuntimeError("SQLite is not supported when ENVIRONMENT=production; use PostgreSQL")
    if "*" in allowed_origins:
        raise RuntimeError("CORS_ALLOWED_ORIGINS must not contain '*' when ENVIRONMENT=production")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Schema is owned by Alembic migrations; creating it implicitly here makes
    # fresh Docker deployments impossible to migrate cleanly.
    validate_production_config()
    from .redis_client import ensure_redis
    await ensure_redis()
    stop = asyncio.Event()
    tasks = []
    if WORKER_ENABLED:
        from .workers.dialer import dialer_loop
        from .workers.extractor import extraction_loop
        tasks = [
            asyncio.create_task(dialer_loop(stop_event=stop)),
            asyncio.create_task(extraction_loop(stop_event=stop)),
        ]
        for task in tasks:
            task.add_done_callback(
                lambda t: log.error("background worker exited unexpectedly", exc_info=t.exception())
                if not t.cancelled() and t.exception() else None
            )
        log.info("background workers started")
    yield
    stop.set()
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="FleetVoice AI", lifespan=lifespan)

allowed_origins = [o.strip() for o in settings.cors_allowed_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

from .api import analytics, auth as auth_api, billing, calls, demo, manifests, operators, webhooks  # noqa: E402

app.include_router(auth_api.router)
app.include_router(billing.router)
app.include_router(demo.router)
app.include_router(manifests.router)
app.include_router(calls.router)
app.include_router(analytics.router)
app.include_router(webhooks.router)
app.include_router(operators.router)


@app.websocket("/ws/call/{call_job_id}")
async def call_ws(ws: WebSocket, call_job_id: str):
    has_signature = bool(
        ws.headers.get("X-Plivo-Signature-V3") and ws.headers.get("X-Plivo-Signature-V3-Nonce")
    )
    allowed = verify_plivo_ws_upgrade(call_job_id, ws.headers, ws.url.query)
    if not allowed and not has_signature:
        # Some Plivo legacy streamers omit the documented V3 upgrade headers.
        # In that case require the random one-time ticket embedded in the
        # answer XML; unsigned requests without that ticket are still rejected.
        allowed = await consume_plivo_stream_ticket(
            call_job_id, ws.query_params.get("stream_token", "")
        )
    log.info(
        "plivo ws upgrade job=%s signed=%s ticket=%s protocol=%s",
        call_job_id, has_signature, bool(ws.query_params.get("stream_token")),
        ws.headers.get("sec-websocket-protocol", ""),
    )
    if not allowed:
        await ws.close(code=4403)
        return
    from .voice.plivo_ws import handle_call_ws
    await handle_call_ws(ws, call_job_id)


@app.get("/media/{key:path}")
async def serve_media(key: str, expires: int = 0, signature: str = ""):
    """Signed local-storage recording streaming (used when no S3 endpoint is configured)."""
    if settings.s3_endpoint_url:
        return JSONResponse({"error": "use presigned S3 urls"}, status_code=404)
    if not verify_media_signature(key, expires, signature):
        return JSONResponse({"error": "invalid or expired recording url"}, status_code=403)
    try:
        data = await asyncio.to_thread(get_recording_bytes, key)
    except (FileNotFoundError, ValueError):
        return JSONResponse({"error": "not found"}, status_code=404)
    from fastapi.responses import Response
    return Response(content=data, media_type="audio/wav")


@app.get("/health")
async def health():
    return {"status": "ok"}
