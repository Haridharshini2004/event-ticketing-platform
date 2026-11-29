from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from src.core.db import DbSession
from src.event.models.event import Ticket
from src.event.models.reservation import Reservation


class ReservationRepository:
    @staticmethod
    def create(
        db: DbSession,
        serialized_data: dict[str, Any]
    ) -> Reservation:
        reservation = Reservation(**serialized_data)

        db.add(reservation)
        # * flushing reservation to get the id
        # * but it can be rolled back if smtg happens.
        db.flush()

        return reservation

    @staticmethod
    def get_reservations(
        db: DbSession,
        event_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ):
        result = db.scalars(
            select(Reservation)
            .where(Reservation.event_id == event_id)
            # One query per relationship for the whole page, not one per row.
            .options(selectinload(Reservation.user), selectinload(Reservation.ticket_type))
            .order_by(Reservation.created_at.desc(), Reservation.id)
            .limit(limit).offset(offset)
        )

        return result

    @staticmethod
    def get_reservations_by_user(db: DbSession, user_id: UUID,
                                 limit: int = 50, offset: int = 0):
        result = db.scalars(
            select(Reservation)
            .where(Reservation.user_id == user_id)
            .options(
                selectinload(Reservation.event),
                selectinload(Reservation.ticket_type),
                selectinload(Reservation.status),
                selectinload(Reservation.tickets).selectinload(Ticket.seat),
            )
            .order_by(Reservation.created_at.desc(), Reservation.id)
            .limit(limit).offset(offset)
        )

        return result

    @staticmethod
    def get_reservation_for_update(
        db: DbSession,
        reservation_id: UUID
    ) -> Reservation | None:
        return db.get(
            Reservation, reservation_id,
            with_for_update=True, populate_existing=True,
        )

    @staticmethod
    def lock_expired(
        db: DbSession, confirmed_status_id: UUID, limit: int = 100
    ) -> list[Reservation]:
        now = datetime.now(UTC).replace(tzinfo=None)
        return list(db.scalars(
            select(Reservation)
            .where(
                Reservation.status_id == confirmed_status_id,
                Reservation.expires_at < now,
            )
            .limit(limit)
            # skip_locked: leave a reservation that is being paid right now.
            .with_for_update(skip_locked=True)
        ))

    @staticmethod
    def get_reservation_by_id(
        db: DbSession,
        reservation_id: UUID
    ) -> Reservation | None:
        reservation: Reservation | None = db.get(Reservation, reservation_id)

        return reservation
