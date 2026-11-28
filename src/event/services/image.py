"""Event photos.

Uploads are decoded and re-encoded rather than stored as sent:
- metadata is dropped, including the GPS location phones embed in photos;
- a file crafted to be both a valid image and something else (a "polyglot")
  can't survive a re-encode;
- big camera originals are scaled to at most 1600 px, so pages stay fast.

Storage: S3 when AWS_S3_BUCKET is set (production; private bucket, served
through short-lived presigned URLs), otherwise a local directory served by the
API (development, or a single-server demo).
"""
import uuid
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from src.core import cache
from src.core.db import DbSession
from src.core.exceptions import BadRequestException, NotFoundException
from src.event import media
from src.event.cache_keys import EVENT_LIST, event_namespace
from src.event.repositories.event import EventRepository
from src.event.services.event import EventService

MAX_IMAGE_BYTES = 5 * 1024 * 1024
ACCEPTED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_SIDE = 1600
# Reject absurd dimensions before decoding pixels (decompression bombs).
MAX_PIXELS = 40_000_000


def normalize_image(data: bytes) -> bytes:
    """Validates by actually decoding, then re-encodes as a clean JPEG."""
    if len(data) > MAX_IMAGE_BYTES:
        raise BadRequestException("Image must be 5 MB or smaller.")
    try:
        probe = Image.open(BytesIO(data))
        if probe.format not in ACCEPTED_FORMATS:
            raise BadRequestException("Only JPEG, PNG, and WEBP are accepted.")
        if probe.width * probe.height > MAX_PIXELS:
            raise BadRequestException("Image dimensions are too large.")
        probe.verify()  # structural check; the object is unusable afterwards
        image = Image.open(BytesIO(data))
        image = ImageOps.exif_transpose(image)  # keep phone photos upright
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        if image.mode not in ("RGB", "L"):
            # Flatten transparency onto white rather than black.
            background = Image.new("RGB", image.size, "white")
            background.paste(image.convert("RGBA"), mask=image.convert("RGBA").split()[3])
            image = background
        out = BytesIO()
        # No exif= / icc_profile= passed: metadata is not carried over.
        image.convert("RGB").save(out, format="JPEG", quality=82, optimize=True, progressive=True)
        return out.getvalue()
    except BadRequestException:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError,
            Image.DecompressionBombError):
        raise BadRequestException("File is not a valid image.") from None


class EventImageService:
    @staticmethod
    def upload(db: DbSession, event_id: uuid.UUID, user_id: uuid.UUID, data: bytes) -> str:
        event = EventService.get_owned_event(db, event_id, user_id)
        jpeg = normalize_image(data)
        # A new key per upload, so browsers and CDNs never show a stale photo.
        key = f"events/{event_id}/{uuid.uuid4()}.jpg"
        media.store(key, jpeg)
        event.image_key = key
        db.commit()
        cache.invalidate(EVENT_LIST, event_namespace(event_id))
        return media.image_url(key)

    @staticmethod
    def get_url(db: DbSession, event_id: uuid.UUID) -> str:
        event = EventRepository.get_event(db, event_id)
        if not event or not event.image_key:
            raise NotFoundException("This event has no image.")
        return media.image_url(event.image_key)
