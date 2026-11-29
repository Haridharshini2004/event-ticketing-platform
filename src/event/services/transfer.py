"""Transferring a paid booking to another account.

Under the reservation's row lock (shared with payment, check-in and
cancellation), the booking moves to the recipient and its pass version is
bumped. The version is part of the signed QR code, so the sender's pass, or
a screenshot of it, is rejected at the door from that moment.

Refunds go to the payment method that paid, so a transferred booking can't
be cancelled for a refund by its new holder. It can be passed on again.
"""
import uuid

from sqlalchemy import func, select

from src.account.models import User
from src.audit import service as audit
from src.core.db import DbSession, atomic_transaction
from src.core.exceptions import BadRequestException, NotFoundException
from src.event.enums import ReservationStatuses
from src.event.repositories.reservation import ReservationRepository


class TransferService:
    @staticmethod
    def transfer(db: DbSession, reservation_id: uuid.UUID, user_id: uuid.UUID,
                 recipient_email: str) -> str:
        with atomic_transaction(db):
            reservation = ReservationRepository.get_reservation_for_update(db, reservation_id)
            if not reservation or reservation.user_id != user_id:
                raise NotFoundException("Reservation not found.")
            if reservation.status.value != ReservationStatuses.COMPLETED.value:
                raise BadRequestException("Only paid bookings can be transferred.")
            if reservation.checked_in_at:
                raise BadRequestException("This ticket has already been used.")
            if reservation.event.canceled_at:
                raise BadRequestException("This event has been cancelled.")
            recipient = db.scalar(select(User).where(
                func.lower(User.email) == recipient_email.strip().lower(), User.is_active))
            if not recipient:
                raise BadRequestException(
                    "No TicketFlow account uses that email. Ask them to sign up first.")
            if recipient.id == user_id:
                raise BadRequestException("You already hold this ticket.")
            if reservation.transferred_from_id is None:
                reservation.transferred_from_id = user_id  # the original payer
            reservation.user_id = recipient.id
            reservation.pass_version += 1
            audit.record(db, "booking.transferred", actor_id=user_id, target_type="reservation",
                         target_id=reservation.id, details={"to_user_id": str(recipient.id)})
            email = recipient.email
        return email
