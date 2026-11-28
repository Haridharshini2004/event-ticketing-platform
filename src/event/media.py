"""Where event photos live and how clients reach them. Kept apart from the
upload service so event responses can build image URLs without import cycles.

S3 when AWS_S3_BUCKET is set (private bucket, short-lived presigned URLs);
otherwise a local directory the API serves under /api/v1/media/.
"""
from functools import lru_cache
from pathlib import Path

import boto3

from src.core.config import settings

MEDIA_URL_PREFIX = "/api/v1/media/"


@lru_cache
def s3_client():
    return boto3.client("s3", region_name=settings.AWS_REGION)


def media_root() -> Path:
    return Path(settings.MEDIA_DIR).resolve()


def image_url(key: str | None) -> str | None:
    """Public URL for a stored image key; None when the event has no photo."""
    if not key:
        return None
    if settings.AWS_S3_BUCKET:
        # Presigning is a local computation, no network call per event.
        return s3_client().generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.AWS_S3_BUCKET, "Key": key},
            ExpiresIn=3600,
        )
    return MEDIA_URL_PREFIX + key


def store(key: str, jpeg: bytes) -> None:
    if settings.AWS_S3_BUCKET:
        s3_client().put_object(Bucket=settings.AWS_S3_BUCKET, Key=key,
                               Body=jpeg, ContentType="image/jpeg")
        return
    root = media_root()
    path = (root / key).resolve()
    if root not in path.parents:  # keys are server-generated, but be strict
        raise ValueError("Invalid image key.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(jpeg)
