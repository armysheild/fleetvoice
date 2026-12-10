import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import settings
from .database import init_db
from .storage import get_recording_bytes

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger(__name__)

WORKER_ENABLED = os.environ.get("FLEETVOICE_WORKER", "0") == "1"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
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
        log.info("background workers started")
    yield
    stop.set()
    for t in tasks:
        t.cancel()


app = FastAPI(title="FleetVoice AI", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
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
    from .voice.plivo_ws import handle_call_ws
    await handle_call_ws(ws, call_job_id)


@app.get("/media/{key:path}")
async def serve_media(key: str):
    """Local-storage recording streaming (used when no S3 endpoint is configured)."""
    if settings.s3_endpoint_url:
        return JSONResponse({"error": "use presigned S3 urls"}, status_code=404)
    try:
        data = await asyncio.to_thread(get_recording_bytes, key)
    except (FileNotFoundError, ValueError):
        return JSONResponse({"error": "not found"}, status_code=404)
    from fastapi.responses import Response
    return Response(content=data, media_type="audio/wav")


@app.get("/health")
async def health():
    return {"status": "ok"}
