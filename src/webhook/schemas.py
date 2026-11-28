import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class WebhookSchema(BaseModel):
    target_url: str = Field(max_length=500)
    event_id: uuid.UUID | None = None


class WebhookResponseSchema(WebhookSchema):
    id: uuid.UUID
    is_active: bool

    model_config = ConfigDict(from_attributes=True)


class WebhookSecretResponseSchema(WebhookResponseSchema):
    """The secret is shown only when created or rotated."""
    secret: str


class DeliveryResponseSchema(BaseModel):
    id: uuid.UUID
    event_type: str
    payload: dict[str, Any]
    status: str
    attempt_count: int
    last_error: str | None
    next_retry_at: datetime | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
