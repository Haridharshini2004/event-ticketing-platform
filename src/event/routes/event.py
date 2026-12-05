from uuid import UUID

from fastapi import Header, Query, Request, Response, UploadFile
from fastapi.routing import APIRouter

from src.account.dependencies import CurrentUser
from src.auth.email_verification import require_verified
from src.core import rate_limit
from src.core.db import DbSession
from src.core.exceptions import NotFoundException
from src.core.http_cache import conditional_json
from src.core.idempotency import IdempotencyService
from src.core.logger import logger
from src.core.pagination import Paging
from src.event.schemas.analytics import EventAnalyticsSchema
from src.event.schemas.event import (
    CancelEventSchema,
    EventCreateSchema,
    EventResponseSchema,
    EventUpdateSchema,
)
from src.event.schemas.queue import QueueStatusSchema
from src.event.schemas.reservation import (
    CheckInRequestSchema,
    CheckInResponseSchema,
    ReservationResponseSchema,
    ReservationSchema,
)
from src.event.schemas.ticket import (
    SeatLayoutSchema,
    SeatSectionSchema,
    TicketTypeCreateSchema,
    TicketTypeResponseSchema,
    TicketTypeUpdateSchema,
)
from src.event.services.analytics import AnalyticsService
from src.event.services.cancellation import CancellationService
from src.event.services.event import EventService
from src.event.services.image import MAX_IMAGE_BYTES, EventImageService
from src.event.services.reservation import ReservationService
from src.event.services.seating import SeatingService
from src.event.services.ticket_pass import TicketPassService
from src.event.services.ticket_type import TicketTypeService
from src.event.services.waiting_queue import WaitingQueueService
from src.event.tasks import refund_canceled_event

router = APIRouter(prefix="/events")


@router.post("/")
def create_events(
    db: DbSession,
    payload: EventCreateSchema,
    current_user: CurrentUser,
) -> EventResponseSchema:
    require_verified(current_user)
    return EventService.create_events(db, payload, current_user.id)


@router.get("/", response_model=list[EventResponseSchema])
def get_events(
    request: Request,
    db: DbSession,
    limit: int = Query(24, ge=1, le=100),
    offset: int = Query(0, ge=0, le=10_000),
    q: str | None = Query(None, max_length=100, description="Search name, city, venue"),
) -> Response:
    """Upcoming events, soonest first. Page with limit/offset; a page shorter
    than `limit` is the last one."""
    events = EventService.get_events(db, limit, offset, (q or "").strip() or None)
    return conditional_json(request, events, list[EventResponseSchema], max_age=5)


# Declared before /{event_id} so "mine" isn't parsed as an id.
@router.get("/mine")
def get_my_events(
    db: DbSession, current_user: CurrentUser, page: Paging
) -> list[EventResponseSchema]:
    """Events the current user organizes, paged."""
    return EventService.get_organizer_events(db, current_user.id, page.limit, page.offset)


@router.get("/{event_id}", response_model=EventResponseSchema)
def get_event(request: Request, db: DbSession, event_id: UUID) -> Response:
    return conditional_json(request, EventService.get_event(db, event_id),
                            EventResponseSchema, max_age=10)


@router.patch("/{event_id}")
def update_event(
    db: DbSession, event: EventUpdateSchema, event_id: UUID,
    current_user: CurrentUser,
) -> EventResponseSchema:
    return EventService.update_event(db, event, event_id, current_user.id)


@router.post("/{event_id}/ticket_types")
def create_ticket_types(
    db: DbSession,
    event_id: UUID,
    payload: TicketTypeCreateSchema,
    current_user: CurrentUser,
) -> TicketTypeResponseSchema:
    EventService.get_owned_event(db, event_id, current_user.id)
    return TicketTypeService.create_ticket_types(db, event_id, payload)


@router.get("/{event_id}/ticket_types", response_model=list[TicketTypeResponseSchema])
def get_ticket_types(
    request: Request,
    db: DbSession,
    event_id: UUID
) -> Response:
    # Short max-age: counts change with every booking (live updates and the
    # booking-time stock check are what's authoritative).
    return conditional_json(request, TicketTypeService.get_ticket_types(db, event_id),
                            list[TicketTypeResponseSchema], max_age=2)


@router.get("/{event_id}/ticket_types/{ticket_type_id}")
def get_ticket_type(
    db: DbSession,
    event_id: UUID,
    ticket_type_id: UUID
) -> TicketTypeResponseSchema:
    return TicketTypeService.get_ticket_type(db, event_id,  ticket_type_id)


@router.patch("/{event_id}/ticket_types/{ticket_type_id}")
def update_ticket_type(
    db: DbSession,
    ticket_type: TicketTypeUpdateSchema,
    event_id: UUID,
    ticket_type_id: UUID,
    current_user: CurrentUser,
) -> TicketTypeResponseSchema:
    EventService.get_owned_event(db, event_id, current_user.id)
    return TicketTypeService.update_ticket_type(db, ticket_type, event_id, ticket_type_id)


@router.post("/{event_id}/ticket_types/{ticket_type_id}/seats", status_code=201)
def create_seat_layout(
    db: DbSession, event_id: UUID, ticket_type_id: UUID,
    payload: SeatLayoutSchema, current_user: CurrentUser,
) -> dict[str, int]:
    """Organizer only: make this ticket type a seated section (rows x seats)."""
    EventService.get_owned_event(db, event_id, current_user.id)
    created = SeatingService.create_layout(db, event_id, ticket_type_id,
                                           payload.rows, payload.seats_per_row)
    return {"seats": created}


@router.get("/{event_id}/seats")
def get_seat_map(db: DbSession, event_id: UUID) -> list[SeatSectionSchema]:
    """Seat maps for every seated ticket type, with live availability."""
    return SeatingService.seat_map(db, event_id)


@router.post("/{event_id}/reservations")
def create_reservations(
    db: DbSession,
    event_id: UUID,
    current_user: CurrentUser,
    payload: ReservationSchema,
    request: Request,
    idempotency_key: str = Header(..., alias="Idempotency-Key", max_length=100),
) -> ReservationResponseSchema:
    rate_limit.hit(rate_limit.RESERVE, str(current_user.id))
    require_verified(current_user)
    raw_body = payload.model_dump_json().encode()

    response, _ = IdempotencyService.execute(
        f"{current_user.id}:{request.url.path}",
        idempotency_key,
        raw_body,
        ReservationService.create_reservations,
        db, event_id, current_user, payload,
    )
    db.close()  # don't hold a connection during response serialization

    return response


@router.get("/{event_id}/reservations")
def get_Reservations(
    db: DbSession,
    event_id: UUID,
    current_user: CurrentUser,
    page: Paging,
) -> list[ReservationResponseSchema]:
    """The event's organizer only (or an admin). Newest first, paged."""
    if not current_user.is_superuser:
        EventService.get_owned_event(db, event_id, current_user.id)
    return ReservationService.get_reservations(db, event_id, page.limit, page.offset)


@router.post("/{event_id}/queue/join")
def join_waiting_queue(
    db: DbSession, event_id: UUID, current_user: CurrentUser
) -> QueueStatusSchema:
    if not EventService.get_event(db, event_id).high_demand:
        raise NotFoundException("This event has no waiting queue.")
    return WaitingQueueService.join(event_id, current_user.id)


@router.get("/{event_id}/queue/status")
def waiting_queue_status(
    event_id: UUID, current_user: CurrentUser
) -> QueueStatusSchema:
    return WaitingQueueService.status(event_id, current_user.id)


@router.get("/{event_id}/analytics")
def event_analytics(
    db: DbSession, event_id: UUID, current_user: CurrentUser
) -> EventAnalyticsSchema:
    return AnalyticsService.for_event(db, event_id, current_user.id)


@router.put("/{event_id}/image")
def upload_event_image(
    db: DbSession, event_id: UUID, file: UploadFile, current_user: CurrentUser
) -> dict[str, str]:
    data = file.file.read(MAX_IMAGE_BYTES + 1)
    return {"image_url": EventImageService.upload(db, event_id, current_user.id, data)}


@router.get("/{event_id}/image")
def get_event_image(db: DbSession, event_id: UUID) -> dict[str, str]:
    return {"image_url": EventImageService.get_url(db, event_id)}


@router.post("/{event_id}/cancel", status_code=202)
def cancel_event(
    db: DbSession, event_id: UUID, payload: CancelEventSchema, current_user: CurrentUser,
) -> dict[str, str]:
    """Organizer only. Stops sales now; every booking is refunded in the
    background (202), and buyers' "My tickets" show the refund."""
    event = EventService.get_owned_event(db, event_id, current_user.id)
    CancellationService.cancel_event(db, event, payload.reason)
    try:
        refund_canceled_event.delay(str(event_id))
    except Exception:  # broker down: the beat sweep finishes it within minutes
        logger.exception("Could not enqueue refunds for cancelled event %s", event_id)
    return {"detail": "Event cancelled. All bookings are being refunded."}


@router.post("/{event_id}/checkin")
def check_in(
    db: DbSession, event_id: UUID, payload: CheckInRequestSchema,
    current_user: CurrentUser,
) -> CheckInResponseSchema:
    """Scan a ticket QR at the door. Organizer only; each pass works once."""
    rate_limit.hit(rate_limit.CHECKIN, str(current_user.id))
    EventService.get_owned_event(db, event_id, current_user.id)
    return TicketPassService.check_in(db, event_id, payload.code)
