"""Razorpay checkout:

1. POST .../razorpay/order   server prices the reservation, creates an order
2. browser runs Razorpay Checkout against that order
3. POST .../razorpay/verify  browser forwards the signed result; we confirm
                             with Razorpay and fulfil
4. POST /payments/razorpay/webhook  Razorpay tells us directly, which covers
                             a browser that closed before step 3

Steps 3 and 4 both end in `settle`, which is idempotent per order. Money that
was captured but can't be turned into tickets (reservation expired or already
paid, price changed) is refunded automatically, never kept.
"""
import uuid

from sqlalchemy import select

from src.core.config import settings
from src.core.db import DbSession, atomic_transaction
from src.core.exceptions import (
    BadRequestException,
    IdempotencyConflictException,
    NotFoundException,
)
from src.core.logger import logger
from src.core.metrics import PAYMENTS
from src.event.models.reservation import Transaction
from src.event.schemas.reservation import PurchaseResponseSchema
from src.event.services.reservation import ReservationService
from src.payment.models import PaymentOrder, PaymentOrderStatus
from src.payment.razorpay import (
    RazorpayClient,
    payment_signature_is_valid,
    to_subunits,
    webhook_signature_is_valid,
)
from src.payment.schemas import RazorpayOrderResponseSchema, RazorpayVerifySchema
from src.webhook.tasks import enqueue as enqueue_webhooks

PROVIDER = "razorpay"


def _require_enabled() -> None:
    if settings.PAYMENT_PROVIDER != PROVIDER:
        raise NotFoundException("Razorpay payments are not enabled.")


class PaymentService:
    @staticmethod
    def create_razorpay_order(
        db: DbSession, reservation_id: uuid.UUID, user_id: uuid.UUID
    ) -> RazorpayOrderResponseSchema:
        _require_enabled()
        with atomic_transaction(db):
            # The reservation lock also serializes concurrent order requests
            # for it, so a double-click can't open two orders.
            reservation = ReservationService.lock_payable_reservation(
                db, reservation_id, user_id)
            amount = ReservationService.amount_due(reservation)

            order = db.scalar(select(PaymentOrder).where(
                PaymentOrder.reservation_id == reservation_id,
                PaymentOrder.status == PaymentOrderStatus.CREATED,
                PaymentOrder.amount == amount,
            ))
            if order is None:
                remote = RazorpayClient.create_order(
                    amount, settings.PAYMENT_CURRENCY, receipt=str(reservation_id),
                    notes={"reservation_id": str(reservation_id),
                           "user_id": str(user_id)})
                order = PaymentOrder(
                    reservation_id=reservation_id, user_id=user_id,
                    provider=PROVIDER, provider_order_id=remote["id"],
                    amount=amount, currency=settings.PAYMENT_CURRENCY)
                db.add(order)

            response = RazorpayOrderResponseSchema(
                reservation_id=reservation_id, order_id=order.provider_order_id,
                amount=to_subunits(amount), currency=order.currency,
                key_id=settings.RAZORPAY_KEY_ID)
        return response

    @staticmethod
    def verify_razorpay_payment(
        db: DbSession,
        reservation_id: uuid.UUID,
        user_id: uuid.UUID,
        payload: RazorpayVerifySchema,
    ) -> PurchaseResponseSchema:
        _require_enabled()
        if not payment_signature_is_valid(
            payload.razorpay_order_id, payload.razorpay_payment_id,
            payload.razorpay_signature,
        ):
            raise BadRequestException("Invalid payment signature.")

        order = db.scalar(select(PaymentOrder).where(
            PaymentOrder.provider_order_id == payload.razorpay_order_id))
        if (not order or order.reservation_id != reservation_id
                or order.user_id != user_id):
            raise NotFoundException("Payment order not found.")

        # The signature proves Razorpay authorized this payment for this
        # order; asking Razorpay directly confirms the money is captured.
        payment = RazorpayClient.fetch_payment(payload.razorpay_payment_id)
        if (payment.get("order_id") != order.provider_order_id
                or payment.get("amount") != to_subunits(order.amount)):
            raise BadRequestException("Payment does not match the order.")
        if payment.get("status") == "authorized":
            payment = RazorpayClient.capture_payment(
                payload.razorpay_payment_id, order.amount, order.currency)
        if payment.get("status") != "captured":
            raise BadRequestException("Payment was not completed.")

        return PaymentService.settle(db, order.id, payload.razorpay_payment_id)

    @staticmethod
    def handle_razorpay_webhook(
        db: DbSession, raw_body: bytes, signature: str | None, event: dict
    ) -> None:
        _require_enabled()
        if not signature or not webhook_signature_is_valid(raw_body, signature):
            raise BadRequestException("Invalid webhook signature.")

        if event.get("event") != "payment.captured":
            return  # acknowledged so Razorpay stops resending it
        entity = event["payload"]["payment"]["entity"]

        order = db.scalar(select(PaymentOrder).where(
            PaymentOrder.provider_order_id == entity.get("order_id")))
        if order is None:
            logger.warning("Razorpay webhook for unknown order %s",
                           entity.get("order_id"))
            return
        if entity.get("amount") != to_subunits(order.amount):
            logger.error("Razorpay amount mismatch on order %s",
                         order.provider_order_id)
            return

        try:
            PaymentService.settle(db, order.id, entity["id"])
        except BadRequestException:
            pass  # refunded; nothing for Razorpay to retry

    @staticmethod
    def settle(
        db: DbSession, order_id: uuid.UUID, payment_id: str
    ) -> PurchaseResponseSchema:
        """Turns a captured payment into tickets, or refunds it. Safe to call
        any number of times for the same payment."""
        refund_reason: str | None = None
        delivery_ids: list[uuid.UUID] = []
        transaction_settled = False

        with atomic_transaction(db):
            # Lock order before reservation, in every path, so verify and the
            # webhook racing on one payment can't deadlock.
            order = db.get(PaymentOrder, order_id, with_for_update=True,
                           populate_existing=True)

            if order.status == PaymentOrderStatus.PAID:
                if order.provider_payment_id == payment_id:
                    response = PurchaseResponseSchema.model_validate(
                        db.get(Transaction, order.transaction_id))
                else:
                    refund_reason = "This order was already paid."
            elif order.status == PaymentOrderStatus.REFUNDED:
                refund_reason = "This payment was refunded."
                if order.provider_payment_id == payment_id:
                    payment_id = None  # already refunded; don't do it twice
            else:
                try:
                    reservation = ReservationService.lock_payable_reservation(
                        db, order.reservation_id, order.user_id)
                    if ReservationService.amount_due(reservation) != order.amount:
                        raise BadRequestException("The ticket price changed.")
                except (BadRequestException, IdempotencyConflictException,
                        NotFoundException) as e:
                    refund_reason = e.message
                    order.status = PaymentOrderStatus.REFUNDED
                    order.provider_payment_id = payment_id
                else:
                    transaction, delivery_ids = ReservationService.fulfil(
                        db, reservation, PROVIDER, order.amount)
                    order.status = PaymentOrderStatus.PAID
                    order.provider_payment_id = payment_id
                    order.transaction_id = transaction.id
                    transaction_settled = True
                    paid_by = (order.user_id, order.reservation_id)
                    db.flush()
                    db.refresh(transaction)
                    response = PurchaseResponseSchema.model_validate(transaction)

            # Inside the order lock, so a concurrent call can't refund the
            # same payment again; asking Razorpay first also covers duplicate
            # webhooks for an extra payment we don't track. If the API call
            # fails, everything rolls back and the webhook retry tries again.
            if (refund_reason and payment_id and
                    RazorpayClient.fetch_payment(payment_id).get("status") != "refunded"):
                refund = RazorpayClient.refund_payment(payment_id)
                if order.provider_payment_id == payment_id:
                    order.provider_refund_id = refund.get("id")
                logger.warning("Refunded Razorpay payment %s: %s",
                               payment_id, refund_reason)

        if refund_reason:
            PAYMENTS.labels(provider=PROVIDER, outcome="refunded").inc()
            raise BadRequestException(
                f"{refund_reason} Your payment has been refunded.")
        if delivery_ids or transaction_settled:
            PAYMENTS.labels(provider=PROVIDER, outcome="paid").inc()
        enqueue_webhooks(delivery_ids)
        if transaction_settled:  # once per payment, however many confirmations arrive
            from src.event.tasks import enqueue_ticket_email
            enqueue_ticket_email(*paid_by)
        return response
