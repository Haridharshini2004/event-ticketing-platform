from typing import Any
import uuid
from src.core import cache
from src.core.db import DbSession
from src.event.cache_keys import EVENT_LIST, event_namespace
from src.core.exceptions import NotFoundException
from src.event.repositories.event import EventRepository
from src.event.schemas.event import EventResponseSchema, EventSchema

from src.event.models.event import Event


class EventService:
    @staticmethod
    def create_events(
        db: DbSession, validated_data: EventSchema, organizer_id: uuid.UUID
    ) -> EventResponseSchema:
        serialized_data: dict[str, Any] = validated_data.model_dump(
            exclude_unset=True)
        serialized_data["organizer_id"] = organizer_id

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
        db: DbSession, organizer_id: uuid.UUID
    ) -> list[EventResponseSchema]:
        # Not cached: small, per-user, and must reflect edits immediately.
        return [
            EventResponseSchema(**event.__dict__, organizer_email=email)
            for event, email in EventRepository.get_events_by_organizer(
                db, organizer_id)
        ]

    @staticmethod
    def get_events(db: DbSession) -> list[EventResponseSchema]:
        def load() -> list[dict]:
            return [
                EventResponseSchema(
                    **event.__dict__, organizer_email=email
                ).model_dump(mode="json")
                for event, email in EventRepository.get_events(db)
            ]

        return [
            EventResponseSchema.model_validate(item)
            for item in cache.get_or_set(EVENT_LIST, "list", load)
        ]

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

        result: Event = EventRepository.update_event(db, serialized_data, event_obj)
        cache.invalidate(EVENT_LIST, event_namespace(event_id))

        return EventResponseSchema.model_validate(result)
