from typing import Any
import uuid
from src.core.db import DbSession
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
    def get_events(db: DbSession) -> list[EventResponseSchema]:
        result = EventRepository.get_events(db)

        return [
            EventResponseSchema(
                **event.__dict__,
                organizer_email=email
            )
            for event, email in result
        ]

    @staticmethod
    def get_event(db: DbSession, event_id: uuid.UUID) -> EventResponseSchema:
        event: Event | None = EventRepository.get_event(db, event_id)

        if not event:
            raise NotFoundException("Event with a given id not found.")

        return EventResponseSchema.model_validate(event)

    @staticmethod
    def update_event(
        db: DbSession, payload: EventSchema, event_id: uuid.UUID, user_id: uuid.UUID
    ) -> EventResponseSchema:
        serialized_data: dict[str, Any] = payload.model_dump(exclude_unset=True)

        event_obj = EventService.get_owned_event(db, event_id, user_id)

        result: Event = EventRepository.update_event(db, serialized_data, event_obj)

        return EventResponseSchema.model_validate(result)
