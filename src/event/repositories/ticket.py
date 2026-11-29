import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from src.core.db import DbSession
from src.core.exceptions import NoEnoughTicketException
from src.core.logger import logger
from src.event.models.event import Ticket


class TicketRepository:
    @staticmethod
    def create(
        db: DbSession,
        event_id,
        reservation_id,
        ticket_quantity,
        status_id,
        ticket_type_id,
        seat_ids=None,
    ) -> list[Ticket]:
        tickets: list[Ticket] = [
            Ticket(
                event_id=event_id,
                reservation_id=reservation_id,
                status_id=status_id,
                ticket_type_id=ticket_type_id,
                seat_id=seat_ids[i] if seat_ids else None,
            )
            for i in range(ticket_quantity)
        ]

        db.add_all(tickets)
        if seat_ids:
            # Surface a seat clash here, as a 409, rather than at commit.
            try:
                db.flush()
            except IntegrityError:
                raise NoEnoughTicketException(
                    "Sorry, one of those seats was just taken. Please pick again.") from None

        return tickets

    @staticmethod
    def update_ticket_by_reservation_id(
        db: DbSession,
        reservation_id,
        status_id: uuid.UUID
    ) -> None:
        try:
            # Bulk Update ticket status
            db.execute(
                update(Ticket)
                .where(Ticket.reservation_id == reservation_id)
                .values(status_id=status_id)
            )
        except Exception as e:
            logger.exception(str(f"Error: {e}"))
            raise e

    @staticmethod
    def delete_by_reservation_id(db: DbSession, reservation_id: uuid.UUID) -> None:
        db.execute(delete(Ticket).where(Ticket.reservation_id == reservation_id))

    @staticmethod
    def get_tickets_by_reservation(reservation_id: uuid.UUID, db: DbSession):
        return list(db.scalars(
            select(Ticket)
            .where(Ticket.reservation_id == reservation_id)
        ))
