"""Recording storage: S3/MinIO when configured, local disk otherwise."""
import logging
import os
import re

from .config import settings

log = logging.getLogger(__name__)


def _safe_key(key: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_\-/\.]+", key) or ".." in key:
        raise ValueError(f"unsafe storage key: {key!r}")
    return key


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
    path = os.path.join(settings.local_storage_dir, key)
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
    with open(os.path.join(settings.local_storage_dir, key), "rb") as f:
        return f.read()


def presigned_url(key: str, expires: int = 3600) -> str:
    """Return a URL the dashboard can use to stream the recording."""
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
        return client.generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.s3_bucket, "Key": key},
            ExpiresIn=expires,
        )
    return f"{settings.public_base_url}/media/{key}"
