import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.account.models import User
from src.core.models import AbstractBaseModel, DataLookup
from src.event.models.event import Event, Ticket, TicketType


class Reservation(AbstractBaseModel):
    __tablename__ = "reservations"
    # Indexes are built CONCURRENTLY by migration d8e2f4a6b1c3; declared
    # here so autogenerate keeps them.
    __table_args__ = (
        Index("ix_reservations_user_created", "user_id", text("created_at DESC")),
        Index("ix_reservations_event_id", "event_id"),
        Index("ix_reservations_status_expires", "status_id", "expires_at"),
    )

    def default_expiry(self) -> datetime:
        """a helper method for calculating a default
        reservation expiration time.

        Returns:
            datetime
        """
        return datetime.now(UTC) + timedelta(minutes=15)

    status_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("data_lookups.id")
    )

    ticket_quantity: Mapped[int] = mapped_column(Integer(), nullable=False)

    reserved_at: Mapped[datetime] = mapped_column(
        DateTime(), default=lambda: datetime.now(UTC)
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(), nullable=False, default=default_expiry
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("users.id"), nullable=False
    )

    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("events.id"), nullable=False
    )

    ticket_type_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("ticket_types.id"), nullable=False
    )

    # Promo applied at booking; the discount is fixed then, so a later edit
    # to the code can't change what this buyer pays.
    promo_code_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("promo_codes.id", ondelete="SET NULL"), nullable=True)
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, default=Decimal("0"), server_default="0")

    # Bumped on transfer: part of the signed QR, so the previous holder's
    # pass (or a screenshot of it) stops working.
    pass_version: Mapped[int] = mapped_column(Integer(), nullable=False, default=0, server_default="0")
    # Who paid, when the booking has been transferred to someone else.
    transferred_from_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("users.id"), nullable=True)

    # Set once at the door; a second scan of the same QR is rejected.
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime())

    # Relationships (user_id, not transferred_from_id: both point at users)
    user: Mapped["User"] = relationship(foreign_keys=[user_id])

    event: Mapped["Event"] = relationship()

    ticket_type: Mapped["TicketType"] = relationship()

    # One ticket per seat/admission. (Was annotated as a single Ticket, which
    # made SQLAlchemy treat it as one-to-one.)
    tickets: Mapped[list["Ticket"]] = relationship(viewonly=True)

    status: Mapped["DataLookup"] = relationship()

    @property
    def is_expired(self) -> bool:
        # The column is naive UTC.
        return datetime.now(UTC).replace(tzinfo=None) > self.expires_at

    def mark_as_completed(self, reservation_status) -> None:
        self.status = reservation_status

    def __repr__(self) -> str:
        return f"Reservation({self.id}) - {self.status} - Expires: {self.expires_at.isoformat()}"


class Transaction(AbstractBaseModel):
    __tablename__: str = "transactions"

    __table_args__ = (
        UniqueConstraint("transaction_date"),
        Index("ix_transactions_reservation_id", "reservation_id"),
    )

    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    payment_status_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("data_lookups.id")
    )

    payment_method: Mapped[str] = mapped_column(String(30), nullable=False)

    refunded_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    provider_refund_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    transaction_date: Mapped[datetime] = mapped_column(
        DateTime(), default=lambda: datetime.now(UTC), nullable=False
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("users.id"), nullable=False
    )

    reservation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("reservations.id"), nullable=False
    )

    # Relationships
    user: Mapped["User"] = relationship()

    payment_status: Mapped["DataLookup"] = relationship()

    reservation: Mapped["Reservation"] = relationship(single_parent=True)

    def __repr__(self) -> str:
        return f"Transaction({self.id}) - {self.payment_status} - ${self.amount}"
