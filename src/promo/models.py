import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from src.core.models import AbstractBaseModel


class PromoCode(AbstractBaseModel):
    __tablename__ = "promo_codes"
    __table_args__ = (
        UniqueConstraint("event_id", "code", name="unq_promo_event_code"),
        # The database refuses to count past the limit, whatever the code does.
        CheckConstraint("used_count >= 0 AND used_count <= max_uses", name="ck_promo_uses"),
        CheckConstraint("percent_off BETWEEN 1 AND 90", name="ck_promo_percent"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False)  # stored upper-case
    percent_off: Mapped[int] = mapped_column(Integer(), nullable=False)
    max_uses: Mapped[int] = mapped_column(Integer(), nullable=False)
    used_count: Mapped[int] = mapped_column(Integer(), nullable=False, default=0, server_default="0")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime())
