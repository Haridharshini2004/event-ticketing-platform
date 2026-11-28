from typing import Any
from uuid import UUID
from src.core import cache
from src.core.db import DbSession
from src.event.cache_keys import event_namespace
from src.core.exceptions import NotFoundException
from src.event.repositories.event import TicketTypeRepository
from src.event.schemas.ticket import TicketTypeSchema, TicketTypeResponseSchema
from src.event.services.stock import StockService

from src.event.models.event import TicketType


class TicketTypeService:
    @staticmethod
    def create_ticket_types(
        db: DbSession,
        event_id: UUID,
        validated_data: TicketTypeSchema
    ) -> TicketTypeResponseSchema:

        serialized_data: dict[str, Any] = validated_data.model_dump(
            exclude_unset=True)

        remaining_tickets: int | None = serialized_data.get("total_tickets")

        serialized_data["remaining_tickets"] = remaining_tickets
        serialized_data["event_id"] = event_id

        instance: TicketType = TicketTypeRepository.create(db, serialized_data)

        # Keep the Redis mirror in sync regardless of the active
        # STOCK_STRATEGY, so flipping the toggle later needs no backfill.
        StockService.seed(instance.id, instance.remaining_tickets)
        cache.invalidate(event_namespace(event_id))

        return TicketTypeResponseSchema.model_validate(instance)

    @staticmethod
    def get_ticket_types(
        db: DbSession,
        event_id: UUID
    ) -> list[TicketTypeResponseSchema]:

        def load() -> list[dict]:
            return [
                TicketTypeResponseSchema.model_validate(t_type).model_dump(mode="json")
                for t_type in TicketTypeRepository.get_ticket_types(db, event_id)
            ]

        return [
            TicketTypeResponseSchema.model_validate(item)
            for item in cache.get_or_set(
                event_namespace(event_id), "ticket_types", load)
        ]

    @staticmethod
    def get_ticket_type(
        db: DbSession,
        event_id: UUID,
        ticket_type_id: UUID
    ) -> TicketTypeResponseSchema:
        ticket_type: TicketType | None = TicketTypeRepository.get_ticket_type(
            db,
            event_id,
            ticket_type_id
        )
        if not ticket_type:
            raise NotFoundException("Ticket Type with a given id not found.")

        return TicketTypeResponseSchema.model_validate(ticket_type)

    @staticmethod
    def update_ticket_type(
        db: DbSession,
        payload: TicketTypeSchema,
        event_id: UUID,
        ticket_type_id: UUID
    ) -> TicketTypeResponseSchema:
        serialized_data: dict[str, Any] = payload.model_dump(exclude_unset=True)

        ticket_type_obj: TicketType | None = TicketTypeRepository.get_ticket_type(
            db,
            event_id,
            ticket_type_id
        )

        if not ticket_type_obj:
            raise NotFoundException("Ticket Type with a given id not found.")

        result: TicketType = TicketTypeRepository.update_ticket_type(db, serialized_data, ticket_type_obj )

        if "remaining_tickets" in serialized_data or "total_tickets" in serialized_data:
            StockService.seed(result.id, result.remaining_tickets)
        cache.invalidate(event_namespace(event_id))

        return TicketTypeResponseSchema.model_validate(result)
