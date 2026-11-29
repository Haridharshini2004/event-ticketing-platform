from uuid import UUID

from fastapi import BackgroundTasks, Header, Request, Response
from fastapi.routing import APIRouter

from src.account.dependencies import CurrentUser
from src.core import rate_limit
from src.core.config import settings
from src.core.db import DbSession
from src.core.idempotency import IdempotencyService
from src.core.pagination import Paging
from src.event.background_tasks import send_email
from src.event.schemas.reservation import (
    CancelBookingResponseSchema,
    MyReservationSchema,
    PurchaseRequestSchema,
    PurchaseResponseSchema,
    TransferSchema,
)
from src.event.services.cancellation import CancellationService
from src.event.services.reservation import ReservationService
from src.event.services.ticket_pass import TicketPassService
from src.event.services.transfer import TransferService

router = APIRouter(prefix="/reservations")


@router.get("/me")
def get_my_reservations(
    db: DbSession,
    current_user: CurrentUser,
    page: Paging,
) -> list[MyReservationSchema]:
    """Newest first, paged."""
    return ReservationService.get_user_reservations(
        db, current_user, page.limit, page.offset)


@router.post("/{reservation_id}/payments")
def purchase_tickets(
    db: DbSession,
    current_user: CurrentUser,
    reservation_id: UUID,
    payload: PurchaseRequestSchema,
    bg_tasks: BackgroundTasks,
    request: Request,
    idempotency_key: str = Header(..., alias="Idempotency-Key", max_length=100),
) -> PurchaseResponseSchema:
    rate_limit.hit(rate_limit.PAY, str(current_user.id))
    raw_body = payload.model_dump_json().encode()

    response, was_replayed = IdempotencyService.execute(
        f"{current_user.id}:{request.url.path}",
        idempotency_key,
        raw_body,
        ReservationService.purchase_tickets,
        db, current_user, reservation_id, payload,
    )
    db.close()  # don't hold a connection during response serialization

    if not was_replayed and settings.EMAILS_ENABLED:
        bg_tasks.add_task(
            send_email,
            user_id=response["user_id"],
            reservation_id=response["reservation_id"]
        )

    return response


@router.get("/{reservation_id}/checkout")
def calculate_total_payment(
    db: DbSession, reservation_id: UUID, current_user: CurrentUser
):
    return ReservationService.calculate_total_payment(
        db, reservation_id, current_user.id)


@router.post("/{reservation_id}/cancel")
def cancel_booking(
    db: DbSession, reservation_id: UUID, current_user: CurrentUser,
) -> CancelBookingResponseSchema:
    """Cancel a hold, or a paid booking for a full refund (until the cutoff
    before the event). Safe to retry: a second call returns 409."""
    rate_limit.hit(rate_limit.PAY, str(current_user.id))
    return CancellationService.cancel_booking(db, reservation_id, current_user.id)


@router.post("/{reservation_id}/transfer")
def transfer_booking(
    db: DbSession, reservation_id: UUID, payload: TransferSchema, current_user: CurrentUser,
) -> dict[str, str]:
    """Give a paid booking to another account. Your pass stops working; the
    recipient sees the ticket in My tickets with a new pass."""
    rate_limit.hit(rate_limit.PAY, str(current_user.id))
    recipient = TransferService.transfer(db, reservation_id, current_user.id, payload.email)
    return {"detail": f"Ticket sent to {recipient}."}


@router.get(
    "/{reservation_id}/qr",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
)
def get_ticket_qr(
    db: DbSession, reservation_id: UUID, current_user: CurrentUser
) -> Response:
    """The entry pass for a paid reservation, as a QR code PNG."""
    png = TicketPassService.qr_png(db, reservation_id, current_user.id)
    return Response(png, media_type="image/png",
                    headers={"Cache-Control": "private, max-age=3600"})
