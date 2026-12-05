import uuid
from typing import Any

from sqlalchemy import func, select

from src.core import cache
from src.core.db import DbSession
from src.core.exceptions import BadRequestException, NotFoundException
from src.event import timezones
from src.event.cache_keys import EVENT_LIST, event_namespace
from src.event.models.event import Event, TicketType
from src.event.repositories.event import EventRepository
from src.event.schemas.event import EventResponseSchema, EventSchema


class EventService:
    @staticmethod
    def create_events(
        db: DbSession, validated_data: EventSchema, organizer_id: uuid.UUID
    ) -> EventResponseSchema:
        serialized_data: dict[str, Any] = validated_data.model_dump(
            exclude_unset=True)
        serialized_data["organizer_id"] = organizer_id
        if "timezone" in serialized_data:
            serialized_data["timezone"] = timezones.resolve(db, serialized_data["timezone"])

        zone = serialized_data.get("timezone", "UTC")
        if timezones.to_utc(serialized_data["end_time"], zone) <= timezones.now_utc():
            raise BadRequestException("The event must end in the future.")

        instance = EventRepository.create(db, serialized_data)
        cache.invalidate(EVENT_LIST)

        return EventResponseSchema.model_validate(instance)

    @staticmethod
    def get_owned_event(
        db: DbSession, event_id: uuid.UUID, user_id: uuid.UUID
    ) -> Event:
        """404 (not 403) for non-owners, so event ownership isn't probeable."""
        event: Event | None = EventRepository.get_event(db, event_id)
        if not event or event.organizer_id != user_id:
            raise NotFoundException("Event not found.")
        return event

    @staticmethod
    def get_organizer_events(
        db: DbSession, organizer_id: uuid.UUID, limit: int, offset: int
    ) -> list[EventResponseSchema]:
        # Not cached: small, per-user, and must reflect edits immediately.
        return [
            EventResponseSchema(**event.__dict__, organizer_email=email,
                                image_url=event.image_url)
            for event, email in EventRepository.get_events_by_organizer(
                db, organizer_id, limit, offset)
        ]

    @staticmethod
    def get_events(db: DbSession, limit: int = 24, offset: int = 0,
                   search: str | None = None) -> list[EventResponseSchema]:
        def load() -> list[dict]:
            return [
                EventResponseSchema(
                    **event.__dict__, organizer_email=email,
                    image_url=event.image_url,
                ).model_dump(mode="json")
                for event, email in EventRepository.get_events(
                    db, limit, offset, search)
            ]

        # Each page is cached under the list's version, so one invalidation
        # drops every page. Searches aren't cached: too many distinct keys
        # for too little reuse.
        rows = load() if search else cache.get_or_set(
            EVENT_LIST, f"page:{limit}:{offset}", load)
        return [EventResponseSchema.model_validate(item) for item in rows]

    @staticmethod
    def get_event(db: DbSession, event_id: uuid.UUID) -> EventResponseSchema:
        def load() -> dict:
            event: Event | None = EventRepository.get_event(db, event_id)
            if not event:
                raise NotFoundException("Event with a given id not found.")
            return EventResponseSchema.model_validate(event).model_dump(mode="json")

        return EventResponseSchema.model_validate(
            cache.get_or_set(event_namespace(event_id), "detail", load))

    @staticmethod
    def update_event(
        db: DbSession, payload: EventSchema, event_id: uuid.UUID, user_id: uuid.UUID
    ) -> EventResponseSchema:
        serialized_data: dict[str, Any] = payload.model_dump(exclude_unset=True)

        event_obj = EventService.get_owned_event(db, event_id, user_id)

        if "timezone" in serialized_data:
            serialized_data["timezone"] = timezones.resolve(db, serialized_data["timezone"])
        zone = serialized_data.get("timezone", event_obj.timezone)
        for field in ("start_time", "end_time"):
            if field in serialized_data:
                serialized_data[field] = timezones.to_local(serialized_data[field], zone)

        start = serialized_data.get("start_time", event_obj.start_time)
        end = serialized_data.get("end_time", event_obj.end_time)
        if end <= start:
            raise BadRequestException("end_time must be after start_time")
        if "total_tickets" in serialized_data:
            allocated = db.scalar(
                select(func.coalesce(func.sum(TicketType.total_tickets), 0))
                .where(TicketType.event_id == event_id))
            if serialized_data["total_tickets"] < allocated:
                raise BadRequestException(
                    f"Ticket types already allocate {allocated} seats; "
                    "reduce them first.")

        result: Event = EventRepository.update_event(db, serialized_data, event_obj)
        cache.invalidate(EVENT_LIST, event_namespace(event_id))

        return EventResponseSchema.model_validate(result)
