"""Recording storage: private S3/MinIO when configured, signed local disk URLs otherwise."""
import hashlib
import hmac
import logging
import os
import re
import time
from urllib.parse import quote

from .config import settings

log = logging.getLogger(__name__)


def _safe_key(key: str) -> str:
    if (not re.fullmatch(r"[A-Za-z0-9_\-/\.]+", key) or ".." in key
            or key.startswith("/") or key.endswith("/") or "//" in key):
        raise ValueError(f"unsafe storage key: {key!r}")
    return key


def _media_secret() -> str:
    if settings.media_signing_secret:
        return settings.media_signing_secret
    if settings.jwt_secret:
        return settings.jwt_secret
    # Dev-only fallback: process-random, so URLs expire across restarts rather
    # than becoming stable public links.
    from .auth import JWT_SECRET
    return JWT_SECRET


def media_signature(key: str, expires_epoch: int) -> str:
    _safe_key(key)
    payload = f"{key}\n{expires_epoch}".encode()
    return hmac.new(_media_secret().encode(), payload, hashlib.sha256).hexdigest()


def verify_media_signature(key: str, expires_epoch: int, signature: str, now: int | None = None) -> bool:
    now = int(time.time()) if now is None else now
    if expires_epoch < now:
        return False
    try:
        expected = media_signature(key, expires_epoch)
    except ValueError:
        return False
    return hmac.compare_digest(expected, signature or "")


def _local_path(key: str) -> str:
    root = os.path.abspath(settings.local_storage_dir)
    path = os.path.abspath(os.path.join(root, key))
    if not path.startswith(root + os.sep):
        raise ValueError(f"unsafe storage key: {key!r}")
    return path


def put_recording(key: str, data: bytes) -> str:
    """Store recording bytes under key. Returns the storage key."""
    _safe_key(key)
    if settings.s3_endpoint_url:
        import boto3  # lazy
        client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
        )
        client.put_object(Bucket=settings.s3_bucket, Key=key, Body=data, ContentType="audio/wav")
        return key
    path = _local_path(key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return key


def get_recording_bytes(key: str) -> bytes:
    _safe_key(key)
    if settings.s3_endpoint_url:
        import boto3
        client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
        )
        obj = client.get_object(Bucket=settings.s3_bucket, Key=key)
        return obj["Body"].read()
    with open(_local_path(key), "rb") as f:
        return f.read()


def presigned_url(key: str, expires: int = 3600) -> str:
    """Return a time-limited URL the dashboard can use to stream the recording."""
    _safe_key(key)
    if settings.s3_endpoint_url:
        import boto3
        client = boto3.client(
            "s3",
            endpoint_url=settings.s3_public_endpoint_url or settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
        )
        return client.generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.s3_bucket, "Key": key},
            ExpiresIn=expires,
        )
    expires_epoch = int(time.time()) + expires
    sig = media_signature(key, expires_epoch)
    return (f"{settings.public_base_url.rstrip('/')}/media/{quote(key, safe='/')}"
            f"?expires={expires_epoch}&signature={sig}")
