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
        if settings.environment == "production":
            raise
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

_ACQUIRE_CPS_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, ARGV[1])
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[2]) then
  redis.call('ZADD', KEYS[1], ARGV[3], ARGV[4])
  redis.call('PEXPIRE', KEYS[1], 5000)
  return 1
end
return 0
"""


async def acquire_cps_token(operator_id: str, max_cps: int) -> bool:
    """Sliding-window rate limiter: at most `max_cps` call starts per second."""
    r = get_redis()
    import time
    import uuid
    now_ms = int(time.time() * 1000)
    member = f"{time.time_ns()}:{uuid.uuid4().hex[:8]}"  # unique even on coarse-granularity clocks
    key = f"cps:{operator_id}"

    async def fallback():
        await r.zremrangebyscore(key, 0, now_ms - 1000)
        if await r.zcard(key) >= max_cps:
            return 0
        await r.zadd(key, {member: now_ms})
        await r.pexpire(key, 5000)
        return 1

    acquired = await _eval_with_fallback(
        r, _ACQUIRE_CPS_LUA, [key],
        [now_ms - 1000, max_cps, now_ms, member], fallback,
    )
    return bool(acquired)


# ---------- Abuse-control fixed windows ----------

async def fixed_window_allow(key: str, limit: int, window_seconds: int) -> bool:
    """Simple Redis fixed-window rate limiter."""
    r = get_redis()
    count = await r.incr(f"ratelimit:{key}")
    if count == 1:
        await r.expire(f"ratelimit:{key}", window_seconds)
    return count <= limit


# ---------- Concurrency and quota reservations ----------

_ACQUIRE_SLOT_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, ARGV[2])
if redis.call('ZSCORE', KEYS[1], ARGV[3]) then return 1 end
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[4]) then
  redis.call('ZADD', KEYS[1], ARGV[1], ARGV[3])
  redis.call('PEXPIRE', KEYS[1], ARGV[5])
  return 1
end
return 0
"""

_ACQUIRE_RESERVATION_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, ARGV[1])
if redis.call('ZSCORE', KEYS[1], ARGV[2]) then return 1 end
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[3]) then
  redis.call('ZADD', KEYS[1], ARGV[4], ARGV[2])
  redis.call('PEXPIRE', KEYS[1], ARGV[5])
  return 1
end
return 0
"""


async def _eval_with_fallback(r, script: str, keys: list[str], args: list, fallback):
    """Run Lua on real Redis; older fakeredis used in tests lacks EVAL."""
    try:
        return int(await r.eval(script, len(keys), *keys, *args))
    except Exception as e:
        if "unknown command" not in str(e).lower():
            raise
    return int(await fallback())


async def acquire_call_slot(operator_id: str, max_concurrency: int, call_job_id: str,
                            stale_after_seconds: int = 600) -> bool:
    """Acquire one active-call slot for a specific job.

    Job ids are zset members, so releasing is idempotent and a crashed worker's
    member becomes stale instead of leaking capacity forever. Lua makes the
    check-and-insert atomic on a real Redis server.
    """
    import time
    r = get_redis()
    key = f"active_calls:{operator_id}"
    now_ms = int(time.time() * 1000)
    stale_before_ms = now_ms - stale_after_seconds * 1000
    ttl_ms = stale_after_seconds * 1000

    async def fallback():
        await r.zremrangebyscore(key, 0, stale_before_ms)
        if await r.zscore(key, call_job_id) is not None:
            return 1
        if await r.zcard(key) < max_concurrency:
            await r.zadd(key, {call_job_id: now_ms})
            await r.pexpire(key, ttl_ms)
            return 1
        return 0

    acquired = await _eval_with_fallback(
        r, _ACQUIRE_SLOT_LUA, [key],
        [now_ms, stale_before_ms, call_job_id, max_concurrency, ttl_ms], fallback,
    )
    return bool(acquired)


async def release_call_slot(operator_id: str, call_job_id: str):
    r = get_redis()
    await r.zrem(f"active_calls:{operator_id}", call_job_id)


async def acquire_quota_reservation(operator_id: str, call_job_id: str,
                                    max_reservations: int,
                                    ttl_seconds: int = 1800) -> bool:
    """Reserve maximum prepaid seconds for one call atomically across workers."""
    import time
    if max_reservations <= 0:
        return False
    r = get_redis()
    key = f"quota_reservations:{operator_id}"
    now_ms = int(time.time() * 1000)
    expires_ms = now_ms + ttl_seconds * 1000
    ttl_ms = ttl_seconds * 1000

    async def fallback():
        await r.zremrangebyscore(key, 0, now_ms)
        if await r.zscore(key, call_job_id) is not None:
            return 1
        if await r.zcard(key) < max_reservations:
            await r.zadd(key, {call_job_id: expires_ms})
            await r.pexpire(key, ttl_ms)
            return 1
        return 0

    acquired = await _eval_with_fallback(
        r, _ACQUIRE_RESERVATION_LUA, [key],
        [now_ms, call_job_id, max_reservations, expires_ms, ttl_ms], fallback,
    )
    return bool(acquired)


async def release_quota_reservation(operator_id: str, call_job_id: str):
    r = get_redis()
    await r.zrem(f"quota_reservations:{operator_id}", call_job_id)


# ---------- Round-robin caller id ----------

async def next_caller_id(operator_id: str, pool: list[str]) -> str:
    if not pool:
        return ""
    r = get_redis()
    idx = await r.incr(f"caller_rr:{operator_id}")
    return pool[(idx - 1) % len(pool)]


# ---------- Extraction idempotency/backoff ----------

async def acquire_extraction_permit(call_job_id: str, lock_seconds: int = 120) -> bool:
    """Return True when this worker may run a costly extraction now."""
    r = get_redis()
    if await r.get(f"extract_backoff:{call_job_id}"):
        return False
    return bool(await r.set(f"extract_lock:{call_job_id}", "1", nx=True, ex=lock_seconds))


async def release_extraction_permit(call_job_id: str):
    await get_redis().delete(f"extract_lock:{call_job_id}")


async def schedule_extraction_backoff(call_job_id: str):
    """Exponential backoff for repeated vendor extraction failures."""
    r = get_redis()
    count = await r.incr(f"extract_failures:{call_job_id}")
    await r.expire(f"extract_failures:{call_job_id}", 86400)
    delay = min(3600, 15 * (2 ** min(count - 1, 6)))
    await r.set(f"extract_backoff:{call_job_id}", "1", ex=int(delay))


async def clear_extraction_state(call_job_id: str):
    r = get_redis()
    await r.delete(f"extract_backoff:{call_job_id}", f"extract_failures:{call_job_id}")
