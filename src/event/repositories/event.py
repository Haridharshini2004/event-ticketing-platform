from typing import Any
from uuid import UUID

from sqlalchemy import func, literal, select, text, update

from src.account.models import User
from src.core.db import DbSession
from src.core.logger import logger
from src.event.models.event import Event, TicketType

# Must match the indexed expression in migration a9f3c2e1d7b4.
# Parenthesized: custom operators like <% bind tighter than || in Postgres.
SEARCH_DOCUMENT = (Event.name + " " + Event.venue + " " + Event.location).self_group()
# Typos score ~0.4-0.6, unrelated text 0 (measured on sample searches).
# Letters swapped in very short words ("pnue") can still miss: a known
# limit of trigram matching.
SEARCH_THRESHOLD = "0.4"


class EventRepository:
    @staticmethod
    def create(db: DbSession, serialized_data) -> Event:
        instance = Event(**serialized_data)

        db.add(instance)
        db.commit()

        db.refresh(instance)

        return instance

    @staticmethod
    def get_events(db: DbSession, limit: int, offset: int,
                   search: str | None = None, upcoming_only: bool = True):
        """Ordered by start time, id (a stable order, so pages don't skip or
        repeat rows). Offset paging is fine at this size; past ~10k rows a
        keyset cursor on (start_time, id) would avoid deep-offset scans."""
        query = (
            db.query(Event, User.email.label("organizer_email"))
            .join(User, Event.organizer_id == User.id)
        )
        if upcoming_only:
            query = query.filter(Event.ends_at >= func.timezone("UTC", func.now()),
                                 Event.canceled_at.is_(None))
        if search:
            # Typo-tolerant: "jaz concrt" finds "Jazz Concert". `<%` is
            # pg_trgm's word-similarity operator; with the threshold set for
            # this transaction it can use the GIN index ix_events_search_trgm
            # (see its migration) instead of scanning every event.
            db.execute(text("SET LOCAL pg_trgm.word_similarity_threshold = :t"
                            ).bindparams(t=SEARCH_THRESHOLD))
            query = query.filter(literal(search).op("<%")(SEARCH_DOCUMENT))
            return (query.order_by(func.word_similarity(search, SEARCH_DOCUMENT).desc(),
                                   Event.start_time, Event.id)
                    .limit(limit).offset(offset).all())
        return (query.order_by(Event.start_time, Event.id)
                .limit(limit).offset(offset).all())

    @staticmethod
    def get_events_by_organizer(db: DbSession, organizer_id: UUID, limit: int, offset: int):
        return (
            db.query(Event, User.email.label("organizer_email"))
            .join(User, Event.organizer_id == User.id)
            .filter(Event.organizer_id == organizer_id)
            .order_by(Event.start_time, Event.id)
            .limit(limit).offset(offset)
            .all()
        )

    @staticmethod
    def get_event(db: DbSession, event_id: UUID) -> Event | None:
        event: Event | None = db.get(Event, event_id)
        return event

    @staticmethod
    def update_event(
        db: DbSession,
        serialized_data: dict[str, Any],
        event_obj
    ) -> Event:
        for key, val in serialized_data.items():
            if getattr(event_obj, key) != val:
                setattr(event_obj, key, val)

        db.commit()
        db.refresh(event_obj)

        return event_obj


class TicketTypeRepository:
    @staticmethod
    def create(db: DbSession, serialized_data: dict[str, Any]) -> TicketType:
        instance = TicketType(**serialized_data)

        db.add(instance)
        db.commit()

        db.refresh(instance)

        return instance

    @staticmethod
    def get_ticket_types(db: DbSession, event_id: UUID):
        try:
            result = db.scalars(
                select(TicketType)
                .where(TicketType.event_id == event_id)
            )

            return result
        except Exception as e:
            logger.exception(f"Error: {str(e)}")
            raise e

    @staticmethod
    def get_ticket_type(
        db: DbSession,
        event_id: UUID,
        ticket_type_id: UUID,
        locking_needed: bool = False
    ) -> TicketType | None:
        # Avoiding unncessesary locking
        if locking_needed:
            # * trigger db row-locking using sqlalchemy with_for_update()
            # * to prevent race codition that leads to overbooking
            t_type: TicketType | None = db.scalar(
                select(TicketType)
                .where(
                    TicketType.id == ticket_type_id,
                    TicketType.event_id == event_id
                )
                # FOR NO KEY UPDATE: still serializes stock updates, but doesn't
                # deadlock with the FK share lock a reservation insert holds.
                .with_for_update(key_share=True)
                # Refresh an already-loaded object with the locked values.
                .execution_options(populate_existing=True)
            )
        else:
            t_type: TicketType | None = db.scalar(
                select(TicketType)
                .where(
                    TicketType.id == ticket_type_id,
                    TicketType.event_id == event_id
                )
            )

        return t_type

    @staticmethod
    def decrement_remaining_tickets(
        db: DbSession,
        ticket_type_id: UUID,
        quantity: int,
    ) -> bool:
        """A relative `remaining_tickets = remaining_tickets - qty` update.
        Safe to call without `with_for_update()`: a single UPDATE statement
        is itself serialized by Postgres at the row level, so this can't
        lose a concurrent decrement the way a read-then-write-back-a-literal
        update could. Used by the redis_atomic stock strategy, where Redis
        (not a DB row lock) is what rejects overselling before this runs.
        """
        result = db.execute(
            update(TicketType)
            .where(
                TicketType.id == ticket_type_id,
                # Backstop in case the Redis counter has drifted high.
                TicketType.remaining_tickets >= quantity,
            )
            .values(remaining_tickets=TicketType.remaining_tickets - quantity)
        )

        return result.rowcount == 1

    @staticmethod
    def release_tickets(db: DbSession, ticket_type_id: UUID, quantity: int) -> None:
        db.execute(
            update(TicketType)
            .where(TicketType.id == ticket_type_id)
            .values(remaining_tickets=TicketType.remaining_tickets + quantity)
        )

    @staticmethod
    def update_ticket_type(
            db: DbSession,
            serialized_data: dict[str, Any],
            ticket_type_obj: TicketType
    ) -> TicketType:
        try:
            for key, val in serialized_data.items():
                if getattr(ticket_type_obj, key) != val:
                    setattr(ticket_type_obj, key, val)
            db.commit()
            db.refresh(ticket_type_obj)

            return ticket_type_obj
        except Exception as e:
            logger.exception(f"Error {str(e)}")
            raise e
