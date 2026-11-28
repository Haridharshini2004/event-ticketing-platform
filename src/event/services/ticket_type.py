from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from src.core import cache
from src.core.db import DbSession, atomic_transaction
from src.core.exceptions import BadRequestException, NotFoundException
from src.event.cache_keys import event_namespace
from src.event.models.event import Event, TicketType
from src.event.repositories.event import TicketTypeRepository
from src.event.schemas.ticket import TicketTypeResponseSchema, TicketTypeSchema
from src.event.services.stock import StockService


def _lock_event(db: DbSession, event_id: UUID) -> Event:
    """Serializes capacity changes for one event. FOR NO KEY UPDATE doesn't
    block the key-share locks that concurrent reservation inserts take."""
    event = db.scalar(
        select(Event).where(Event.id == event_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True))
    if not event:
        raise NotFoundException("Event not found.")
    return event


def _allocated(db: DbSession, event_id: UUID, excluding: UUID | None = None) -> int:
    query = select(func.coalesce(func.sum(TicketType.total_tickets), 0)).where(
        TicketType.event_id == event_id)
    if excluding:
        query = query.where(TicketType.id != excluding)
    return db.scalar(query)


class TicketTypeService:
    @staticmethod
    def create_ticket_types(
        db: DbSession,
        event_id: UUID,
        validated_data: TicketTypeSchema
    ) -> TicketTypeResponseSchema:

        serialized_data: dict[str, Any] = validated_data.model_dump(
            exclude_unset=True)
        serialized_data["remaining_tickets"] = serialized_data["total_tickets"]
        serialized_data["event_id"] = event_id

        with atomic_transaction(db):
            event = _lock_event(db, event_id)
            free = event.total_tickets - _allocated(db, event_id)
            if serialized_data["total_tickets"] > free:
                raise BadRequestException(
                    f"Only {free} of the event's {event.total_tickets} seats "
                    "are unallocated.")
            instance = TicketType(**serialized_data)
            db.add(instance)
        db.refresh(instance)

        # Keep the Redis mirror in sync regardless of the active
        # STOCK_STRATEGY, so flipping the toggle later needs no backfill.
        StockService.sync_after_commit(instance.id, instance.remaining_tickets)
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

        with atomic_transaction(db):
            event = _lock_event(db, event_id)
            # Same lock the booking path takes, so no sale lands mid-edit.
            ticket_type = TicketTypeRepository.get_ticket_type(
                db, event_id, ticket_type_id, locking_needed=True)
            if not ticket_type:
                raise NotFoundException("Ticket Type with a given id not found.")

            new_total = serialized_data.get("total_tickets")
            if new_total is not None and new_total != ticket_type.total_tickets:
                sold = ticket_type.total_tickets - ticket_type.remaining_tickets
                if new_total < sold:
                    raise BadRequestException(
                        f"{sold} tickets are already sold or held; the total "
                        "can't go below that.")
                free = event.total_tickets - _allocated(db, event_id, excluding=ticket_type_id)
                if new_total > free:
                    raise BadRequestException(
                        f"Only {free} of the event's {event.total_tickets} "
                        "seats are unallocated.")
                # Remaining moves with the total; sold tickets stay sold.
                ticket_type.remaining_tickets = new_total - sold
            for key, value in serialized_data.items():
                setattr(ticket_type, key, value)
        db.refresh(ticket_type)

        if new_total is not None:
            # After commit, so Redis never runs ahead of the DB.
            StockService.sync_after_commit(ticket_type.id, ticket_type.remaining_tickets)
        cache.invalidate(event_namespace(event_id))

        return TicketTypeResponseSchema.model_validate(ticket_type)
