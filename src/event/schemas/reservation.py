import uuid
from datetime import UTC, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from src.account.schemas import UserResponseSchema
from src.core.schemas import BaseResponseSchema, DataLookupResponseSchema
from src.event.schemas.ticket import TicketTypeSchema


class ReservationSchema(BaseModel):
    ticket_quantity: int = Field(gt=0, le=10)
    ticket_type_id: uuid.UUID
    # Required for seated ticket types, one per ticket; omitted otherwise.
    seat_ids: list[uuid.UUID] | None = Field(default=None, max_length=10)
    promo_code: str | None = Field(default=None, max_length=30)

    model_config: ConfigDict = {
        "from_attributes": True
    }


class ReservationResponseSchema(BaseModel, BaseResponseSchema):
    user: UserResponseSchema
    ticket_type: TicketTypeSchema
    ticket_quantity: int
    model_config: ConfigDict = {
        "from_attributes": True
    }


class CheckoutSummaryResponseSchema(BaseModel):
    reservation_id: uuid.UUID
    event_id: uuid.UUID
    event_name: str
    ticket_type: str
    quantity: int
    unit_price: Decimal
    discount: Decimal = Decimal("0")
    total_price: Decimal
    status: str
    expires_at: datetime


class PurchaseRequestSchema(BaseModel):
    payment_method: str
    amount: Decimal


class PurchaseResponseSchema(BaseResponseSchema, PurchaseRequestSchema):
    reservation_id: uuid.UUID
    user_id: uuid.UUID
    model_config: ConfigDict = {
        "from_attributes": True
    }


class TransactionResponseSchema(BaseModel, BaseResponseSchema):
    transaction_date: datetime
    # TODO: consider doing this amount calculation in the backend
    amount: Decimal
    reservation: ReservationSchema
    payment_method: str
    payment_status: DataLookupResponseSchema

    model_config: ConfigDict = {
        "from_attributes": True
    }


def _seat_labels(r) -> list[str]:
    seats = [t.seat for t in r.tickets if t.seat]
    return [s.label for s in sorted(seats, key=lambda s: (s.row_number or 0, s.seat_number))]


def _cancel_info(r) -> dict:
    """Server-side answer to "can I cancel this?", so the UI never guesses."""
    from datetime import timedelta

    from src.core.config import settings
    now = datetime.now(UTC).replace(tzinfo=None)
    status = r.status.value.removeprefix("reservation_status_")
    deadline = r.event.starts_at - timedelta(hours=settings.CANCELLATION_CUTOFF_HOURS)
    if status == "confirmed":
        return {"can_cancel": r.expires_at > now}
    if status == "completed" and not r.checked_in_at and not r.transferred_from_id:
        return {"can_cancel": r.event.canceled_at is not None or now < deadline,
                "refundable_until": deadline}
    return {}


class MyReservationSchema(BaseModel):
    """One row of the buyer's "my tickets" page."""
    id: uuid.UUID
    event_id: uuid.UUID
    event_name: str
    event_start_time: datetime = Field(description="Wall-clock time at the venue")
    event_timezone: str
    venue: str
    location: str
    ticket_type_name: str
    ticket_quantity: int
    unit_price: Decimal
    total_price: Decimal
    status: str = Field(description="confirmed, completed, canceled or refunded")
    expires_at: datetime
    checked_in_at: datetime | None
    created_at: datetime
    seats: list[str] = Field(default_factory=list, description="Seat labels, e.g. A1")
    received_by_transfer: bool = False
    event_canceled: bool = False
    can_cancel: bool = False
    refundable_until: datetime | None = Field(default=None, description="UTC")

    @classmethod
    def from_reservation(cls, r) -> "MyReservationSchema":
        return cls(
            id=r.id, event_id=r.event_id, event_name=r.event.name,
            event_start_time=r.event.start_time,
            event_timezone=r.event.timezone, venue=r.event.venue,
            location=r.event.location, ticket_type_name=r.ticket_type.name,
            ticket_quantity=r.ticket_quantity, unit_price=r.ticket_type.price,
            total_price=r.ticket_type.price * r.ticket_quantity - r.discount_amount,
            status=r.status.value.removeprefix("reservation_status_"),
            expires_at=r.expires_at, checked_in_at=r.checked_in_at,
            created_at=r.created_at,
            event_canceled=r.event.canceled_at is not None,
            seats=_seat_labels(r),
            received_by_transfer=r.transferred_from_id is not None,
            **_cancel_info(r),
        )


class CheckInRequestSchema(BaseModel):
    code: str = Field(min_length=1, max_length=200)


class CheckInResponseSchema(BaseModel):
    reservation_id: uuid.UUID
    holder_email: str
    ticket_type_name: str
    ticket_quantity: int
    checked_in_at: datetime


class CancelBookingResponseSchema(BaseModel):
    status: str
    refunded_amount: Decimal


class TransferSchema(BaseModel):
    email: str = Field(min_length=3, max_length=50)
