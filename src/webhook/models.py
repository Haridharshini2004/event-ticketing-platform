import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.core.models import AbstractBaseModel


class Webhook(AbstractBaseModel):
    __tablename__ = "webhooks"
    __table_args__ = (Index("ix_webhooks_event_id", "event_id"),)

    organizer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("users.id"), nullable=False, index=True)
    # Null means every event this organizer owns.
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("events.id"), nullable=True)
    target_url: Mapped[str] = mapped_column(String(500), nullable=False)
    secret: Mapped[str] = mapped_column(String(100), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True)


class WebhookDelivery(AbstractBaseModel):
    """Written in the same DB transaction as the booking (an outbox), so a
    notification can't be lost if the broker is down at that moment."""

    __tablename__ = "webhook_deliveries"

    webhook_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("webhooks.id"), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON(), nullable=False)
    # pending -> delivered | failed
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text(), nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
