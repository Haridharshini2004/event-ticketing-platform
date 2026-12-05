import uuid
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from src.core.schemas import BaseResponseSchema, PatchSchema
from src.event.schemas.event import EventSchema


class TicketTypeSchema(BaseModel):
    name: str
    description: str
    price: Decimal
    total_tickets: int

    model_config: ConfigDict = {
        "from_attributes": True
    }


class UpdateTicketTypeSchema(BaseModel):
    name: str | None = None
    description: str | None = None
    price: Decimal | None = None
    total_tickets: int | None = None

    model_config: ConfigDict = {
        "from_attributes": True
    }


class TicketTypeResponseSchema(TicketTypeSchema, BaseResponseSchema):
    remaining_tickets: int
    event_id: uuid.UUID

    model_config: ConfigDict = {
        "from_attributes": True
    }


class TicketSchema(BaseModel):
    price: Decimal
    status: str
    event_id: uuid.UUID
    ticket_type_id: uuid.UUID
    seat_id: uuid.UUID

    model_config: ConfigDict = {
        "from_attributes": True
    }


class TicketResponseSchema(TicketSchema, BaseResponseSchema):
    status: str
    price: Decimal
    ticket: TicketSchema
    event: EventSchema

    model_config: ConfigDict = {
        "from_attributes": True
    }


Price = Field(ge=0, le=1_000_000, max_digits=9, decimal_places=2)


class TicketTypeCreateSchema(TicketTypeSchema):
    name: str = Field(min_length=1, max_length=50)
    description: str = Field(max_length=1000)
    price: Decimal = Price
    total_tickets: int = Field(gt=0, le=1_000_000)


class TicketTypeUpdateSchema(UpdateTicketTypeSchema, PatchSchema):
    name: str | None = Field(default=None, min_length=1, max_length=50)
    description: str | None = Field(default=None, max_length=1000)
    price: Decimal | None = Field(default=None, ge=0, le=1_000_000, max_digits=9, decimal_places=2)
    total_tickets: int | None = Field(default=None, gt=0, le=1_000_000)


class SeatLayoutSchema(BaseModel):
    rows: int = Field(ge=1, le=52)
    seats_per_row: int = Field(ge=1, le=60)


class SeatSchema(BaseModel):
    id: uuid.UUID
    label: str
    row: int
    number: int
    available: bool


class SeatSectionSchema(BaseModel):
    ticket_type_id: uuid.UUID
    section: str
    seats: list[SeatSchema]
