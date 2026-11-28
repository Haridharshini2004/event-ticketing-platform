import json
from uuid import UUID

from fastapi import APIRouter, Header, Request
from starlette.concurrency import run_in_threadpool

from src.account.dependencies import CurrentUser
from src.core import rate_limit
from src.core.config import settings
from src.core.db import DbSession
from src.core.exceptions import BadRequestException
from src.event.schemas.reservation import PurchaseResponseSchema
from src.payment.schemas import RazorpayOrderResponseSchema, RazorpayVerifySchema
from src.payment.services import PaymentService

router = APIRouter(tags=["Payment"])


@router.get("/payments/config")
def payment_config() -> dict[str, str]:
    """Tells the frontend which checkout to show. key_id is public by design."""
    return {
        "provider": settings.PAYMENT_PROVIDER,
        "currency": settings.PAYMENT_CURRENCY,
        "razorpay_key_id": settings.RAZORPAY_KEY_ID
        if settings.PAYMENT_PROVIDER == "razorpay" else "",
    }


@router.post("/reservations/{reservation_id}/payments/razorpay/order")
def create_razorpay_order(
    db: DbSession, reservation_id: UUID, current_user: CurrentUser
) -> RazorpayOrderResponseSchema:
    rate_limit.hit(rate_limit.PAY, str(current_user.id))
    return PaymentService.create_razorpay_order(db, reservation_id, current_user.id)


@router.post("/reservations/{reservation_id}/payments/razorpay/verify")
def verify_razorpay_payment(
    db: DbSession,
    reservation_id: UUID,
    payload: RazorpayVerifySchema,
    current_user: CurrentUser,
) -> PurchaseResponseSchema:
    rate_limit.hit(rate_limit.PAY, str(current_user.id))
    return PaymentService.verify_razorpay_payment(
        db, reservation_id, current_user.id, payload)


# No user auth: Razorpay calls this, and the HMAC signature is the auth.
@router.post("/payments/razorpay/webhook")
async def razorpay_webhook(
    request: Request,
    db: DbSession,
    x_razorpay_signature: str | None = Header(default=None),
) -> dict[str, str]:
    raw_body = await request.body()  # the signature covers the exact bytes
    try:
        event = json.loads(raw_body)
    except ValueError:
        raise BadRequestException("Body is not JSON.") from None
    await run_in_threadpool(
        PaymentService.handle_razorpay_webhook,
        db, raw_body, x_razorpay_signature, event)
    return {"status": "ok"}
