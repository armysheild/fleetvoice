"""Plivo V3 webhook and audio-stream signature validation."""
import logging

from .config import settings

log = logging.getLogger(__name__)


def plivo_ws_url(call_job_id: str) -> str:
    host = settings.public_base_url.replace("https://", "").replace("http://", "").rstrip("/")
    scheme = "ws" if settings.public_base_url.startswith("http://") else "wss"
    return f"{scheme}://{host}/ws/call/{call_job_id}"


def _dev_signature_bypass_allowed() -> bool:
    return not settings.plivo_auth_token and settings.environment != "production"


def verify_plivo_signature(method: str, url: str, headers, params: dict | None = None) -> bool:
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
        log.warning("plivo webhook missing V3 signature headers")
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


def verify_plivo_ws_upgrade(call_job_id: str, headers) -> bool:
    """Verify the signed WebSocket upgrade Plivo performs for audio streaming."""
    return verify_plivo_signature("GET", plivo_ws_url(call_job_id), headers, {})
