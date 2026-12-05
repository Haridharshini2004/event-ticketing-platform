from datetime import datetime
from zoneinfo import ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.core.schemas import BaseResponseSchema, PatchSchema
from src.event.timezones import ALIASES, to_local


class EventSchema(BaseModel):
    name: str
    description: str
    location: str
    venue: str
    total_tickets: int
    start_time: datetime
    end_time: datetime
    timezone: str = "UTC"
    high_demand: bool = False

    model_config: ConfigDict = {
        "from_attributes": True
    }


class UpdateEventSchema(BaseModel):
    name: str | None = None
    description: str | None = None
    location: str | None = None
    venue: str | None = None
    total_tickets: int | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    timezone: str | None = None
    high_demand: bool | None = None


class EventResponseSchema(EventSchema, BaseResponseSchema):
    organizer_email: str
    image_url: str | None = None
    canceled_at: datetime | None = None
    cancel_reason: str | None = None

    model_config: ConfigDict = {
        "from_attributes": True
    }


# Input schemas carry the validation; the response schemas above stay loose
# so reading an old row can never fail.
class EventCreateSchema(EventSchema):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=5000)
    location: str = Field(min_length=1, max_length=100)
    venue: str = Field(min_length=1, max_length=100)
    total_tickets: int = Field(gt=0, le=1_000_000)
    timezone: str = Field(default="UTC", max_length=64)

    @model_validator(mode="after")
    def _ends_after_start(self):
        # An aware time is an instant; store it as the venue's wall clock.
        zone = ALIASES.get(self.timezone, self.timezone)
        try:
            self.start_time = to_local(self.start_time, zone)
            self.end_time = to_local(self.end_time, zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"Unknown time zone: {self.timezone}") from None
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        return self


class EventUpdateSchema(UpdateEventSchema, PatchSchema):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, min_length=1, max_length=5000)
    location: str | None = Field(default=None, min_length=1, max_length=100)
    venue: str | None = Field(default=None, min_length=1, max_length=100)
    total_tickets: int | None = Field(default=None, gt=0, le=1_000_000)
    timezone: str | None = Field(default=None, max_length=64)


class CancelEventSchema(BaseModel):
    reason: str | None = Field(default=None, max_length=300)
