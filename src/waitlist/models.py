import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from src.core.models import AbstractBaseModel


class WaitlistEntry(AbstractBaseModel):
    """A buyer waiting for a sold-out ticket type. When seats come back
    (hold expired, booking cancelled), the longest-waiting entries are
    emailed, one per freed ticket, first come first served."""

    __tablename__ = "waitlist_entries"
    __table_args__ = (
        UniqueConstraint("ticket_type_id", "user_id", name="unq_waitlist_user"),
        Index("ix_waitlist_queue", "ticket_type_id", "notified_at", "created_at"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    ticket_type_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("ticket_types.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime())
