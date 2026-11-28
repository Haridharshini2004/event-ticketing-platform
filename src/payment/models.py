import uuid
from decimal import Decimal

from sqlalchemy import ForeignKey, Numeric, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from src.core.models import AbstractBaseModel


class PaymentOrderStatus:
    CREATED = "created"      # order exists at the gateway, nothing captured
    PAID = "paid"            # captured and fulfilled; transaction_id is set
    REFUNDED = "refunded"    # captured but not fulfillable, so refunded


class PaymentOrder(AbstractBaseModel):
    """One gateway order per checkout attempt for a reservation."""

    __tablename__ = "payment_orders"

    reservation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("reservations.id"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("users.id"), nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    provider_order_id: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=PaymentOrderStatus.CREATED)
    provider_payment_id: Mapped[str | None] = mapped_column(
        String(64), unique=True)
    provider_refund_id: Mapped[str | None] = mapped_column(String(64))
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("transactions.id"))
