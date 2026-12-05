import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.account.models import User
from src.core.models import AbstractBaseModel, DataLookup
from src.event.timezones import to_utc


class Event(AbstractBaseModel):
    __tablename__: str = "events"
    # Indexes are built CONCURRENTLY by migration d8e2f4a6b1c3; declared
    # here so autogenerate keeps them.
    __table_args__ = (
        Index("ix_events_organizer_id", "organizer_id"),
        Index("ix_events_start_time_id", "start_time", "id"),
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False)

    organizer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("users.id"))

    description: Mapped[str] = mapped_column(Text())

    location: Mapped[str] = mapped_column(String(100), nullable=False)

    venue: Mapped[str] = mapped_column(String(100), nullable=False)

    total_tickets: Mapped[int] = mapped_column(Integer(), nullable=False)

    start_time: Mapped[datetime] = mapped_column(DateTime(), nullable=False)

    end_time: Mapped[datetime] = mapped_column(DateTime(), nullable=False)

    # start_time and end_time are wall-clock times in this IANA zone.
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="UTC", server_default="UTC")

    # The same moments in naive UTC, usable on an instance and in a query.
    @hybrid_property
    def starts_at(self) -> datetime:
        return to_utc(self.start_time, self.timezone)

    @starts_at.inplace.expression
    @classmethod
    def _starts_at_sql(cls):
        return func.timezone("UTC", func.timezone(cls.timezone, cls.start_time))

    @hybrid_property
    def ends_at(self) -> datetime:
        return to_utc(self.end_time, self.timezone)

    @ends_at.inplace.expression
    @classmethod
    def _ends_at_sql(cls):
        return func.timezone("UTC", func.timezone(cls.timezone, cls.end_time))

    # Booking a high-demand event requires admission from the waiting queue.
    high_demand: Mapped[bool] = mapped_column(
        Boolean(), nullable=False, default=False, server_default=false())

    # Relationships
    organizer: Mapped["User"] = relationship()

    ticket_types: Mapped[list["TicketType"]
                         ] = relationship(back_populates="event")

    seats: Mapped[list["Seat"]] = relationship(back_populates="event")

    @property
    def organizer_email(self) -> str:
        return self.organizer.email

    image_key: Mapped[str | None] = mapped_column(String(200), nullable=True)

    # Set once the day-before reminder emails have gone out (claimed
    # atomically, so overlapping beat runs never send twice).
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)

    # Set when the organizer cancels; every paid booking is then refunded.
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)

    @property
    def image_url(self) -> str | None:
        from src.event.media import image_url
        return image_url(self.image_key)

    def __repr__(self) -> str:
        return f"Event {self.name} by {self.organizer.username}"


class TicketType(AbstractBaseModel):
    __tablename__: str = "ticket_types"
    __table_args__ = (Index("ix_ticket_types_event_id", "event_id"),)

    name: Mapped[str] = mapped_column(String(50), nullable=False)

    description: Mapped[str] = mapped_column(Text(), nullable=False)

    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    total_tickets: Mapped[int] = mapped_column(Integer(), nullable=False)

    remaining_tickets: Mapped[int] = mapped_column(Integer())

    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("events.id"))

    # Relationships
    event: Mapped["Event"] = relationship(back_populates="ticket_types")

    def set_remaining_ticketon_first_creation(self) -> None:
        self.remaining_tickets = self.total_tickets

    def update_remaining_tickets(self, quantity: int) -> None:
        self.remaining_tickets -= quantity

    def __repr__(self) -> str:
        return f"{self.name}::{self.total_tickets}"


class Seat(AbstractBaseModel):
    __tablename__ = "seats"

    __table_args__ = (
        # Position is (section, row, number); the original constraint left
        # the row out, so A1 and B1 collided.
        UniqueConstraint("ticket_type_id", "row_number", "seat_number",
                         name="unq_seat_position"),
        Index("ix_seats_ticket_type_id", "ticket_type_id"),
    )

    # A seat is taken exactly when a ticket row points at it: holds and sales
    # create tickets, and expiry/cancellation delete them. UNIQUE(seat_id) on
    # tickets makes double-booking a seat impossible at the database level.
    section: Mapped[str] = mapped_column(String(50), nullable=False)
    ticket_type_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("ticket_types.id", ondelete="CASCADE"), nullable=True)

    row_number: Mapped[int] = mapped_column(Integer(), nullable=True)

    seat_number: Mapped[int] = mapped_column(Integer(), nullable=False)

    # Legacy column, unused (availability comes from tickets, see above).
    status_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("data_lookups.id"), nullable=True)

    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("events.id"))

    # Relationships
    status: Mapped["DataLookup"] = relationship()

    event: Mapped["Event"] = relationship(back_populates="seats")

    ticket: Mapped["Ticket"] = relationship(back_populates="seat")

    @property
    def label(self) -> str:
        """A1, A2 ... B1: row letter(s) then seat number."""
        n, letters = self.row_number or 1, ""
        while n:
            n, r = divmod(n - 1, 26)
            letters = chr(65 + r) + letters
        return f"{letters}{self.seat_number}"

    def __repr__(self) -> str:
        return f"Seat {self.section} {self.label}"


class Ticket(AbstractBaseModel):
    __tablename__: str = "tickets"

    __table_args__ = (
        UniqueConstraint("seat_id"),
        Index("ix_tickets_reservation_id", "reservation_id"),
        Index("ix_tickets_ticket_type_id", "ticket_type_id"),
    )

    status_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("data_lookups.id"), nullable=False
    )

    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("events.id"), nullable=False
    )

    ticket_type_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("ticket_types.id"), nullable=False
    )

    seat_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("seats.id"), nullable=True
    )

    reservation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("reservations.id"), nullable=False
    )
    # Relationships
    status: Mapped["DataLookup"] = relationship()

    event: Mapped["Event"] = relationship()

    ticket_type: Mapped["TicketType"] = relationship()

    seat: Mapped["Seat"] = relationship(
        back_populates="ticket", single_parent=True)

    def __repr__(self) -> str:
        return f"Ticket {self.status} - ${self.ticket_type}"
