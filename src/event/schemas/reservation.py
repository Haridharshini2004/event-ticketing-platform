import uuid
from decimal import Decimal
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
from src.account.schemas import UserResponseSchema
from src.core.schemas import BaseResponseSchema, DataLookupResponseSchema
from src.event.schemas.ticket import TicketTypeSchema


class ReservationSchema(BaseModel):
    ticket_quantity: int = Field(gt=0, le=10)
    ticket_type_id: uuid.UUID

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


class MyReservationSchema(BaseModel):
    """One row of the buyer's "my tickets" page."""
    id: uuid.UUID
    event_id: uuid.UUID
    event_name: str
    event_start_time: datetime
    venue: str
    location: str
    ticket_type_name: str
    ticket_quantity: int
    unit_price: Decimal
    total_price: Decimal
    status: str = Field(description="confirmed, completed or canceled")
    expires_at: datetime
    checked_in_at: datetime | None
    created_at: datetime

    @classmethod
    def from_reservation(cls, r) -> "MyReservationSchema":
        return cls(
            id=r.id, event_id=r.event_id, event_name=r.event.name,
            event_start_time=r.event.start_time, venue=r.event.venue,
            location=r.event.location, ticket_type_name=r.ticket_type.name,
            ticket_quantity=r.ticket_quantity, unit_price=r.ticket_type.price,
            total_price=r.ticket_type.price * r.ticket_quantity,
            status=r.status.value.removeprefix("reservation_status_"),
            expires_at=r.expires_at, checked_in_at=r.checked_in_at,
            created_at=r.created_at,
        )


class CheckInRequestSchema(BaseModel):
    code: str = Field(min_length=1, max_length=200)


class CheckInResponseSchema(BaseModel):
    reservation_id: uuid.UUID
    holder_email: str
    ticket_type_name: str
    ticket_quantity: int
    checked_in_at: datetime
