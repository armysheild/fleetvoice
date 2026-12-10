"""Shared async redis client. Tests inject fakeredis via `set_redis`."""
import json
from typing import Optional

import redis.asyncio as aioredis

from .config import settings

_client = None


def get_redis():
    global _client
    if _client is None:
        _client = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _client


async def ensure_redis() -> None:
    """Verify connectivity once at startup; fall back to in-process fakeredis
    for local dev when no server is reachable (single-process deployments only —
    production must run a real Redis since state must be shared across workers)."""
    global _client
    r = get_redis()
    try:
        await r.ping()
    except Exception:
        import logging
        logging.getLogger(__name__).warning(
            "Redis unreachable at %s — falling back to in-process fakeredis (dev mode)",
            settings.redis_url,
        )
        import fakeredis.aioredis
        _client = fakeredis.aioredis.FakeRedis(decode_responses=True)


def set_redis(client):
    """Inject a client (e.g. fakeredis) — used by tests."""
    global _client
    _client = client


async def save_transcript(call_job_id: str, transcript: list[dict], ttl: int = 86400):
    r = get_redis()
    await r.set(f"transcript:{call_job_id}", json.dumps(transcript), ex=ttl)


async def load_transcript(call_job_id: str) -> Optional[list[dict]]:
    r = get_redis()
    raw = await r.get(f"transcript:{call_job_id}")
    return json.loads(raw) if raw else None


# ---------- CPS token bucket ----------

async def acquire_cps_token(operator_id: str, max_cps: int) -> bool:
    """Sliding-window rate limiter: at most `max_cps` call starts per second."""
    r = get_redis()
    import time
    now = time.time()
    import uuid
    member = f"{time.time_ns()}:{uuid.uuid4().hex[:8]}"  # unique even on coarse-granularity clocks
    key = f"cps:{operator_id}"
    pipe = r.pipeline()
    pipe.zremrangebyscore(key, 0, now - 1.0)
    pipe.zcard(key)
    pipe.zadd(key, {member: now})
    pipe.expire(key, 5)
    results = await pipe.execute()
    count_before = results[1]
    if count_before >= max_cps:
        # over limit — remove the entry we optimistically added
        await r.zrem(key, member)
        return False
    return True


# ---------- Concurrency semaphore ----------

async def acquire_call_slot(operator_id: str, max_concurrency: int) -> bool:
    r = get_redis()
    key = f"active_calls:{operator_id}"
    count = await r.incr(key)
    await r.expire(key, 7200)
    if count > max_concurrency:
        await r.decr(key)
        return False
    return True


async def release_call_slot(operator_id: str):
    r = get_redis()
    key = f"active_calls:{operator_id}"
    count = await r.decr(key)
    if count < 0:
        await r.set(key, 0)


# ---------- Round-robin caller id ----------

async def next_caller_id(operator_id: str, pool: list[str]) -> str:
    if not pool:
        return ""
    r = get_redis()
    idx = await r.incr(f"caller_rr:{operator_id}")
    return pool[(idx - 1) % len(pool)]
