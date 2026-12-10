"""Plivo V3 webhook and audio-stream signature validation."""
import logging
from urllib.parse import urlsplit

from .config import settings
from .redis_client import get_redis

log = logging.getLogger(__name__)


def plivo_ws_url(call_job_id: str) -> str:
    host = settings.public_base_url.replace("https://", "").replace("http://", "").rstrip("/")
    scheme = "ws" if settings.public_base_url.startswith("http://") else "wss"
    return f"{scheme}://{host}/ws/call/{call_job_id}"


def plivo_ws_signature_url(call_job_id: str) -> str:
    """URL form Plivo actually signs for stream upgrades.

    Plivo signs the ``http://`` form of the WebSocket host/path and excludes the
    query string, even though the stream URL itself is ``wss://``. This mirrors
    Plivo's own voice-agent examples and stream CLI implementation.
    """
    host = urlsplit(settings.public_base_url).netloc
    return f"http://{host}/ws/call/{call_job_id}"


def _dev_signature_bypass_allowed() -> bool:
    return not settings.plivo_auth_token and settings.environment != "production"


def verify_plivo_signature(method: str, url: str, headers, params: dict | None = None, *, warn_missing: bool = True) -> bool:
    """Validate Plivo's current X-Plivo-Signature-V3 headers.

    Development without credentials may bypass validation; production never does.
    """
    if _dev_signature_bypass_allowed():
        return True
    if not settings.plivo_auth_token:
        log.error("PLIVO_AUTH_TOKEN is required for webhook signature validation")
        return False
    signature = headers.get("X-Plivo-Signature-V3", "")
    nonce = headers.get("X-Plivo-Signature-V3-Nonce", "")
    if not signature or not nonce:
        if warn_missing:
            log.warning("plivo webhook missing V3 signature headers; header keys=%s", ",".join(sorted(headers.keys())))
        return False
    try:
        from plivo.utils import validate_v3_signature
        return bool(validate_v3_signature(
            method.upper(), url, nonce, settings.plivo_auth_token, signature, params or {}
        ))
    except Exception as e:
        log.warning("plivo signature validation failed: %s", e)
        return False


def verify_plivo_http_request(request, params: dict | None = None) -> bool:
    """Verify a callback using the externally visible URL Plivo originally dialed."""
    url = settings.public_base_url.rstrip("/") + request.url.path
    if request.url.query:
        url += f"?{request.url.query}"
    return verify_plivo_signature(request.method, url, request.headers, params)


def verify_plivo_ws_upgrade(call_job_id: str, headers, query: str = "") -> bool:
    """Verify the signed WebSocket upgrade Plivo performs for audio streaming.

    Plivo's current examples say stream signatures use the http:// host/path form
    without the query, but deployed streamers have varied across query/scheme
    handling. Accept any of those exact signed URL forms; all still require the
    correct account-auth-token HMAC and nonce.
    """
    host = urlsplit(settings.public_base_url).netloc
    path = f"/ws/call/{call_job_id}"
    suffix = f"?{query}" if query else ""
    candidates = [
        f"http://{host}{path}",
        f"http://{host}{path}{suffix}",
        f"wss://{host}{path}",
        f"wss://{host}{path}{suffix}",
    ]
    return any(
        verify_plivo_signature("GET", url, headers, {}, warn_missing=False)
        for url in candidates
    )


async def consume_plivo_stream_ticket(call_job_id: str, ticket: str) -> bool:
    """Consume a one-time media-stream ticket for deployments where Plivo's
    legacy streamer does not attach the documented V3 signature headers.

    The ticket is random, single-use, short-lived, and bound to exactly one call
    job. It is not a fallback for invalid signed requests; it is only used when
    Plivo omits signature headers entirely.
    """
    if not ticket:
        return False
    key = f"plivo-stream-ticket:{ticket}"
    redis = get_redis()
    try:
        value = await redis.getdel(key)
    except AttributeError:
        value = await redis.get(key)
        if value:
            await redis.delete(key)
    return bool(value and str(value) == call_job_id)
