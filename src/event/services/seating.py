"""Reserved seating.

An organizer turns a ticket type into a seated section by generating a grid
(rows x seats per row = the ticket type's total). Buyers then pick exact
seats. Availability isn't stored on the seat: a seat is taken while a ticket
row references it, and tickets.seat_id is UNIQUE, so if two buyers grab the
same seat at the same instant the database lets exactly one insert through
and the other gets a clean 409. Holds that expire and bookings that are
cancelled delete their tickets, which frees the seats with no extra code.
"""
import uuid

from sqlalchemy import exists, func, select

from src.core import cache
from src.core.db import DbSession, atomic_transaction
from src.core.exceptions import BadRequestException, NotFoundException
from src.event.cache_keys import event_namespace
from src.event.models.event import Seat, Ticket, TicketType

MAX_ROWS, MAX_PER_ROW = 52, 60


class SeatingService:
    @staticmethod
    def create_layout(db: DbSession, event_id: uuid.UUID, ticket_type_id: uuid.UUID,
                      rows: int, seats_per_row: int) -> int:
        if not (1 <= rows <= MAX_ROWS and 1 <= seats_per_row <= MAX_PER_ROW):
            raise BadRequestException(f"Use 1-{MAX_ROWS} rows and 1-{MAX_PER_ROW} seats per row.")
        with atomic_transaction(db):
            ticket_type = db.scalar(select(TicketType).where(
                TicketType.id == ticket_type_id, TicketType.event_id == event_id)
                .with_for_update(key_share=True))
            if not ticket_type:
                raise NotFoundException("Ticket type not found.")
            if rows * seats_per_row != ticket_type.total_tickets:
                raise BadRequestException(
                    f"{rows} × {seats_per_row} = {rows * seats_per_row} seats, but this ticket "
                    f"type has {ticket_type.total_tickets} tickets. They must match.")
            if ticket_type.remaining_tickets != ticket_type.total_tickets:
                raise BadRequestException("Tickets have already been sold; the layout can't change now.")
            if db.scalar(select(exists().where(Seat.ticket_type_id == ticket_type_id))):
                raise BadRequestException("This ticket type already has a seat map.")
            db.add_all(
                Seat(event_id=event_id, ticket_type_id=ticket_type_id, section=ticket_type.name[:50],
                     row_number=r, seat_number=n)
                for r in range(1, rows + 1) for n in range(1, seats_per_row + 1))
        cache.invalidate(event_namespace(event_id))
        return rows * seats_per_row

    @staticmethod
    def seat_map(db: DbSession, event_id: uuid.UUID) -> list[dict]:
        """Every seated ticket type with its seats and whether each is free.
        Not cached: availability must be live."""
        taken = select(Ticket.seat_id).where(Ticket.seat_id.isnot(None)).scalar_subquery()
        seats = db.execute(
            select(Seat, Seat.id.in_(taken).label("taken"))
            .where(Seat.event_id == event_id, Seat.ticket_type_id.isnot(None))
            .order_by(Seat.ticket_type_id, Seat.row_number, Seat.seat_number)).all()
        sections: dict[uuid.UUID, dict] = {}
        for seat, is_taken in seats:
            section = sections.setdefault(seat.ticket_type_id, {
                "ticket_type_id": seat.ticket_type_id, "section": seat.section, "seats": []})
            section["seats"].append({"id": seat.id, "label": seat.label, "row": seat.row_number,
                                     "number": seat.seat_number, "available": not is_taken})
        return list(sections.values())

    @staticmethod
    def check_selection(db: DbSession, ticket_type_id: uuid.UUID,
                        seat_ids: list[uuid.UUID] | None, quantity: int) -> list[uuid.UUID] | None:
        """Seated ticket types need exactly `quantity` distinct seats from
        their own map; general admission must not send seats."""
        seated = db.scalar(select(func.count()).select_from(Seat)
                           .where(Seat.ticket_type_id == ticket_type_id))
        if not seated:
            if seat_ids:
                raise BadRequestException("This ticket type has no assigned seats.")
            return None
        if not seat_ids or len(seat_ids) != quantity or len(set(seat_ids)) != quantity:
            raise BadRequestException(f"Choose exactly {quantity} different seat(s).")
        valid = db.scalar(select(func.count()).select_from(Seat).where(
            Seat.id.in_(seat_ids), Seat.ticket_type_id == ticket_type_id))
        if valid != quantity:
            raise BadRequestException("One or more seats don't belong to this ticket type.")
        return list(seat_ids)
