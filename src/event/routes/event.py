from uuid import UUID
from fastapi import Header, Request, UploadFile
from fastapi.routing import APIRouter
from src.account.dependencies import CurrentUser
from src.core.db import DbSession
from src.core.exceptions import NotFoundException
from src.core.idempotency import IdempotencyService
from src.event.schemas.event import EventSchema, EventResponseSchema, UpdateEventSchema
from src.event.schemas.reservation import (
     CheckInRequestSchema,
     CheckInResponseSchema,
     ReservationResponseSchema,
     ReservationSchema
)
from src.event.services.ticket_pass import TicketPassService
from src.event.schemas.ticket import TicketTypeResponseSchema, TicketTypeSchema, UpdateTicketTypeSchema
from src.event.services.event import EventService
from src.event.services.image import EventImageService, MAX_IMAGE_BYTES
from src.event.services.analytics import AnalyticsService
from src.event.schemas.analytics import EventAnalyticsSchema
from src.event.services.reservation import ReservationService
from src.event.services.ticket_type import TicketTypeService
from src.event.services.waiting_queue import WaitingQueueService
from src.event.schemas.queue import QueueStatusSchema

router = APIRouter(prefix="/events")


@router.post("/")
def create_events(
    db: DbSession,
    payload: EventSchema,
    current_user: CurrentUser,
) -> EventResponseSchema:
    return EventService.create_events(db, payload, current_user.id)


@router.get("/")
def get_events(db: DbSession) -> list[EventResponseSchema]:
    return EventService.get_events(db)


# Declared before /{event_id} so "mine" isn't parsed as an id.
@router.get("/mine")
def get_my_events(
    db: DbSession, current_user: CurrentUser
) -> list[EventResponseSchema]:
    """Events the current user organizes."""
    return EventService.get_organizer_events(db, current_user.id)


@router.get("/{event_id}")
def get_event(db: DbSession, event_id: UUID) -> EventResponseSchema:
    return EventService.get_event(db, event_id)


@router.patch("/{event_id}")
def update_event(
    db: DbSession, event: UpdateEventSchema, event_id: UUID,
    current_user: CurrentUser,
) -> EventResponseSchema:
    return EventService.update_event(db, event, event_id, current_user.id)


@router.post("/{event_id}/ticket_types")
def create_ticket_types(
    db: DbSession,
    event_id: UUID,
    payload: TicketTypeSchema,
    current_user: CurrentUser,
) -> TicketTypeResponseSchema:
    EventService.get_owned_event(db, event_id, current_user.id)
    return TicketTypeService.create_ticket_types(db, event_id, payload)


@router.get("/{event_id}/ticket_types")
def get_ticket_types(
    db: DbSession,
    event_id: UUID
) -> list[TicketTypeResponseSchema]:
    return TicketTypeService.get_ticket_types(db, event_id)


@router.get("/{event_id}/ticket_types/{ticket_type_id}")
def get_ticket_type(
    db: DbSession,
    event_id: UUID,
    ticket_type_id
) -> TicketTypeResponseSchema:
    return TicketTypeService.get_ticket_type(db, event_id,  ticket_type_id)


@router.patch("/{event_id}/ticket_types/{ticket_type_id}")
def update_ticket_type(
    db: DbSession,
    ticket_type: UpdateTicketTypeSchema,
    event_id: UUID,
    ticket_type_id: UUID,
    current_user: CurrentUser,
) -> TicketTypeResponseSchema:
    EventService.get_owned_event(db, event_id, current_user.id)
    return TicketTypeService.update_ticket_type(db, ticket_type, event_id, ticket_type_id)


@router.post("/{event_id}/reservations")
def create_reservations(
    db: DbSession,
    event_id: UUID,
    current_user: CurrentUser,
    payload: ReservationSchema,
    request: Request,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
) -> ReservationResponseSchema:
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
) -> list[ReservationResponseSchema]:
    """The event's organizer only (or an admin)."""
    if not current_user.is_superuser:
        EventService.get_owned_event(db, event_id, current_user.id)
    return ReservationService.get_reservations(db, event_id)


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


@router.post("/{event_id}/checkin")
def check_in(
    db: DbSession, event_id: UUID, payload: CheckInRequestSchema,
    current_user: CurrentUser,
) -> CheckInResponseSchema:
    """Scan a ticket QR at the door. Organizer only; each pass works once."""
    EventService.get_owned_event(db, event_id, current_user.id)
    return TicketPassService.check_in(db, event_id, payload.code)
