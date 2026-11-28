import uuid
from functools import lru_cache
from io import BytesIO

import boto3
from PIL import Image, UnidentifiedImageError

from src.core.config import settings
from src.core.db import DbSession
from src.core.exceptions import BadRequestException, NotFoundException
from src.event.repositories.event import EventRepository
from src.event.services.event import EventService

MAX_IMAGE_BYTES = 5 * 1024 * 1024
FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


@lru_cache
def s3_client():
    return boto3.client("s3", region_name=settings.AWS_REGION)


def _require_bucket() -> str:
    if not settings.AWS_S3_BUCKET:
        raise BadRequestException("Image storage is not configured.")
    return settings.AWS_S3_BUCKET


def _presigned(key: str) -> str:
    return s3_client().generate_presigned_url(
        "get_object",
        Params={"Bucket": settings.AWS_S3_BUCKET, "Key": key},
        ExpiresIn=3600,
    )


class EventImageService:
    @staticmethod
    def upload(db: DbSession, event_id: uuid.UUID, user_id: uuid.UUID, data: bytes) -> str:
        event = EventService.get_owned_event(db, event_id, user_id)
        bucket = _require_bucket()
        if len(data) > MAX_IMAGE_BYTES:
            raise BadRequestException("Image must be 5 MB or smaller.")
        # Trust the bytes, not the client's filename or content type.
        try:
            image = Image.open(BytesIO(data))
            image.verify()
        except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
            raise BadRequestException("File is not a valid image.")
        if image.format not in FORMATS:
            raise BadRequestException("Only JPEG, PNG, and WEBP are accepted.")

        key = f"events/{event_id}/{uuid.uuid4()}.{FORMATS[image.format]}"
        s3_client().put_object(
            Bucket=bucket, Key=key, Body=data,
            ContentType=Image.MIME[image.format])
        event.image_key = key
        db.commit()
        return _presigned(key)

    @staticmethod
    def get_url(db: DbSession, event_id: uuid.UUID) -> str:
        event = EventRepository.get_event(db, event_id)
        _require_bucket()
        if not event or not event.image_key:
            raise NotFoundException("This event has no image.")
        return _presigned(event.image_key)
