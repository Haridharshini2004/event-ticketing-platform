"""Entry passes: a QR code per paid reservation, checked in once at the door.

The QR holds `TKT1.<reservation id>.<signature>`. The signature is an HMAC
keyed from SECRET_KEY, so a pass can't be forged or altered to point at
someone else's reservation, and the scanner needs no extra lookup to reject
junk. Single use is enforced in the database (row lock + checked_in_at), not
by the code itself, so screenshots of a used pass are rejected too.
"""
import hashlib
import hmac
import uuid
from datetime import datetime, timezone
from io import BytesIO

import qrcode

from src.core.config import settings
from src.core.metrics import CHECKINS
from src.core.db import DbSession, atomic_transaction
from src.core.exceptions import (
    BadRequestException,
    IdempotencyConflictException,
    NotFoundException,
)
from src.event.enums import ReservationStatuses
from src.event.repositories.reservation import ReservationRepository
from src.event.schemas.reservation import CheckInResponseSchema

PREFIX = "TKT1"
# Separate key per purpose, so a pass signature is useless anywhere else.
_KEY = hmac.new(settings.SECRET_KEY.encode(), b"ticket-pass-v1",
                hashlib.sha256).digest()


def _signature(reservation_id: uuid.UUID) -> str:
    return hmac.new(_KEY, str(reservation_id).encode(),
                    hashlib.sha256).hexdigest()[:32]


def pass_code(reservation_id: uuid.UUID) -> str:
    return f"{PREFIX}.{reservation_id}.{_signature(reservation_id)}"


def parse_pass_code(code: str) -> uuid.UUID:
    try:
        prefix, raw_id, signature = code.strip().split(".")
        reservation_id = uuid.UUID(raw_id)
    except ValueError:
        CHECKINS.labels(outcome="invalid").inc()
        raise BadRequestException("Not a valid ticket code.")
    if prefix != PREFIX or not hmac.compare_digest(
            signature, _signature(reservation_id)):
        CHECKINS.labels(outcome="invalid").inc()
        raise BadRequestException("Not a valid ticket code.")
    return reservation_id


class TicketPassService:
    @staticmethod
    def qr_png(db: DbSession, reservation_id: uuid.UUID,
               user_id: uuid.UUID) -> bytes:
        reservation = ReservationRepository.get_reservation_by_id(
            db, reservation_id)
        if not reservation or reservation.user_id != user_id:
            raise NotFoundException("Reservation not found.")
        if reservation.status.value != ReservationStatuses.COMPLETED.value:
            raise BadRequestException("Only paid reservations have a ticket.")
        buffer = BytesIO()
        qrcode.make(pass_code(reservation_id)).save(buffer, format="PNG")
        return buffer.getvalue()

    @staticmethod
    def check_in(db: DbSession, event_id: uuid.UUID,
                 code: str) -> CheckInResponseSchema:
        """Caller must already have checked the user organizes event_id."""
        reservation_id = parse_pass_code(code)
        with atomic_transaction(db):
            # The lock makes two scanners at two gates admit a pass once.
            reservation = ReservationRepository.get_reservation_for_update(
                db, reservation_id)
            if not reservation or reservation.event_id != event_id:
                raise NotFoundException("This ticket is not for this event.")
            if reservation.status.value != ReservationStatuses.COMPLETED.value:
                raise BadRequestException("This ticket has not been paid for.")
            if reservation.checked_in_at is not None:
                CHECKINS.labels(outcome="duplicate").inc()
                raise IdempotencyConflictException(
                    "Already checked in at "
                    f"{reservation.checked_in_at:%Y-%m-%d %H:%M} UTC.")
            reservation.checked_in_at = datetime.now(
                timezone.utc).replace(tzinfo=None)
            response = CheckInResponseSchema(
                reservation_id=reservation.id,
                holder_email=reservation.user.email,
                ticket_type_name=reservation.ticket_type.name,
                ticket_quantity=reservation.ticket_quantity,
                checked_in_at=reservation.checked_in_at,
            )
        CHECKINS.labels(outcome="admitted").inc()
        return response
