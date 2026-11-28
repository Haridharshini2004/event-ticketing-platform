from decimal import Decimal
import uuid
from contextlib import nullcontext
from typing import Any
from src.account.dependencies import CurrentUser
from src.core import cache
from src.core.config import settings
from src.core.db import DbSession, atomic_transaction
from src.core.exceptions import (
    BadRequestException,
    IdempotencyConflictException,
    InternalInvariantError,
    NoEnoughTicketException,
    NotFoundException,
)
from src.core.models import DataLookup
from src.core.repositories import DataLookupRepository
from src.event.cache_keys import event_namespace
from src.event.models.event import Event, Ticket, TicketType
from src.event.models.reservation import Reservation, Transaction
from src.event.repositories.event import TicketTypeRepository
from src.event.repositories.reservation import ReservationRepository
from src.event.repositories.ticket import TicketRepository
from src.event.repositories.transaction import TransactionRepository
from src.event.services.stock import StockService, StockDecrementResult
from src.event.services.waiting_queue import WaitingQueueService
from src.ledger.services import LedgerService
from src.webhook.services import WebhookService
from src.webhook.tasks import enqueue as enqueue_webhooks
from src.event.schemas.reservation import (
    CheckoutSummaryResponseSchema,
    PurchaseRequestSchema,
    PurchaseResponseSchema,
    ReservationResponseSchema,
    ReservationSchema,
    TransactionResponseSchema
)
from src.event.enums import (
    RESERVATION_STATUS_TYPE,
    TICKET_STATUS_TYPE,
    TRANSACTION_PAYMENT_STATUS_TYPE,
    ReservationStatuses,
    TicketStatuses,
    TransactionPaymentStatuses
)


class ReservationService:
    @staticmethod
    def create_reservations(
        db: DbSession,
        event_id: uuid.UUID,
        current_user: CurrentUser,
        validated_data: ReservationSchema
    ) -> ReservationResponseSchema:
        serialized_data: dict[str, Any] = validated_data.model_dump(
            exclude_unset=True)

        serialized_data["event_id"] = event_id
        serialized_data["user_id"] = current_user.id
        ticket_type_id = serialized_data.get("ticket_type_id")
        ticket_quantity = serialized_data.get("ticket_quantity")

        # VALIDATION of the ticket type belongs to event
        ticket_type: TicketType | None = TicketTypeRepository.get_ticket_type(
            db, event_id, ticket_type_id)

        if not ticket_type:
            raise NotFoundException("Valid ticket type not found.")

        reservation_confirmed_status: DataLookup | None = (
            DataLookupRepository.get_status_by_type(
                db,
                RESERVATION_STATUS_TYPE,
                ReservationStatuses.CONFIRMED.value,
            )
        )

        if not reservation_confirmed_status:
            raise InternalInvariantError(
                "ReservationStatuses.CONFIRMED DataLookup not found."
            )

        serialized_data["status"] = reservation_confirmed_status

        event: Event = db.get(Event, event_id)
        admission = (
            WaitingQueueService.consume_admission(event_id, current_user.id)
            if event.high_demand else nullcontext()
        )

        with admission, atomic_transaction(db):
            reservation = ReservationRepository.create(
                db,
                serialized_data
            )

            ReservationService.create_tickets(
                db,
                reservation.id,
                event_id,
                ticket_type_id,
                ticket_quantity
            )

            db.refresh(reservation)

        cache.invalidate(event_namespace(event_id))

        return ReservationResponseSchema.model_validate(reservation)

        # @staticmethod
        # def assign_seats(
        #     db: DbSession,
        #     event_id: uuid.UUID,
        #     ticket_type_id: uuid.UUID,
        #     ticket_quantity: int,
        # ) -> Sequence[Seat]:
        #     try:
        #         seat_available_status: DataLookup | None = db.scalar(
        #             select(DataLookup).where(
        #                 DataLookup.type == SeatStatuses.TYPE.value,
        #                 DataLookup.value == SeatStatuses.AVAILABLE.value,
        #             )
        #         )

        #         seat_reserved_status: DataLookup | None = db.scalar(
        #             select(DataLookup).where(
        #                 DataLookup.type == SeatStatuses.TYPE.value,
        #                 DataLookup.value == SeatStatuses.RESERVED.value,
        #             )
        #         )

        #         if not seat_available_status:
        #             raise InternalInvariantError(
        #                 "SeatStatuses.AVAILABLE DataLookup not found."
        #             )

        #         if not seat_reserved_status:
        #             raise InternalInvariantError(
        #                 "SeatStatuses.RESERVED DataLookup not found."
        #             )

        #         seats: Sequence[Seat] = db.scalars(
        #             select(Seat)
        #             .where(
        #                 Seat.event_id == event_id,
        #                 Seat.status_id == seat_available_status
        #             )
        #             .order_by(Seat.section)
        #             .limit(ticket_quantity)
        #         ).all()

        #         if len(seats) < ticket_quantity:
        #             raise ValueError("No Enough available seats.")

        #         for seat in seats:
        #             seat.status = seat_reserved_status

        #         return seats

        #     except Exception as e:
        #         raise e

    @staticmethod
    def create_tickets(
        db: DbSession,
        reservation_id: uuid.UUID,
        event_id: uuid.UUID,
        ticket_type_id: uuid.UUID,
        ticket_quantity: int,
    ) -> list[Ticket]:
        ticket_status: DataLookup | None = DataLookupRepository.get_status_by_type(
            db,
            TICKET_STATUS_TYPE,
            TicketStatuses.ACTIVE.value,
        )
        if not ticket_status:
            raise InternalInvariantError(
                "TicketStatuses.ACTIVE DataLookup not found.")

        # Two interchangeable concurrency strategies for the same
        # invariant (never sell more than remaining_tickets) — see
        # settings.STOCK_STRATEGY for the trade-off.
        if settings.STOCK_STRATEGY == "redis_atomic":
            return ReservationService._create_tickets_redis_atomic(
                db, reservation_id, event_id, ticket_type_id,
                ticket_quantity, ticket_status.id
            )

        return ReservationService._create_tickets_db_lock(
            db, reservation_id, event_id, ticket_type_id,
            ticket_quantity, ticket_status.id
        )

    @staticmethod
    def _create_tickets_db_lock(
        db: DbSession,
        reservation_id: uuid.UUID,
        event_id: uuid.UUID,
        ticket_type_id: uuid.UUID,
        ticket_quantity: int,
        ticket_status_id: uuid.UUID,
    ) -> list[Ticket]:
        t_type: TicketType | None = TicketTypeRepository.get_ticket_type(
            db=db,
            event_id=event_id,
            ticket_type_id=ticket_type_id,
            # db level row-locking to avoid race condition.
            locking_needed=True
        )

        if not t_type:
            raise NotFoundException("Ticket type not found.")

        remaining_tickets: int = t_type.remaining_tickets

        if remaining_tickets < ticket_quantity:
            raise NoEnoughTicketException(
                f"No enough tickets available. Only {remaining_tickets} left."
            )

        tickets: list[Ticket] = TicketRepository.create(
            db,
            event_id,
            reservation_id,
            ticket_quantity,
            ticket_status_id,
            ticket_type_id
        )

        t_type.update_remaining_tickets(ticket_quantity)

        return tickets

    @staticmethod
    def _create_tickets_redis_atomic(
        db: DbSession,
        reservation_id: uuid.UUID,
        event_id: uuid.UUID,
        ticket_type_id: uuid.UUID,
        ticket_quantity: int,
        ticket_status_id: uuid.UUID,
    ) -> list[Ticket]:
        # No row lock needed here: Redis is what rejects overselling, so
        # this read is just for existence + a seed value if Redis is empty.
        t_type: TicketType | None = TicketTypeRepository.get_ticket_type(
            db=db,
            event_id=event_id,
            ticket_type_id=ticket_type_id,
        )

        if not t_type:
            raise NotFoundException("Ticket type not found.")

        decrement_result = StockService.try_decrement(
            ticket_type_id, ticket_quantity)

        if decrement_result == StockDecrementResult.NOT_SEEDED:
            StockService.seed_if_missing(
                ticket_type_id, t_type.remaining_tickets)
            decrement_result = StockService.try_decrement(
                ticket_type_id, ticket_quantity)

        if decrement_result == StockDecrementResult.NOT_SEEDED:
            raise InternalInvariantError(
                "Stock counter could not be seeded.")

        if decrement_result == StockDecrementResult.INSUFFICIENT_STOCK:
            raise NoEnoughTicketException(
                f"No enough tickets available. Only {t_type.remaining_tickets} left."
            )

        try:
            tickets: list[Ticket] = TicketRepository.create(
                db,
                event_id,
                reservation_id,
                ticket_quantity,
                ticket_status_id,
                ticket_type_id
            )

            if not TicketTypeRepository.decrement_remaining_tickets(
                db, ticket_type_id, ticket_quantity
            ):
                raise NoEnoughTicketException()
        except Exception:
            # The DB write failed/rolled back — give the tickets back to
            # Redis so it doesn't stay permanently lower than the DB.
            StockService.increment(ticket_type_id, ticket_quantity)
            raise

        return tickets

    @staticmethod
    def get_reservations(
        db: DbSession,
        event_id: uuid.UUID,
    ) -> list[ReservationResponseSchema]:
        result = ReservationRepository.get_reservations(db, event_id)

        return [ReservationResponseSchema.model_validate(res) for res in result]

    @staticmethod
    def get_user_reservations(
        db: DbSession,
        current_user: CurrentUser
    ):
        result = ReservationRepository.get_reservations_by_user(
            db,
            current_user.id
        )

        return [ReservationResponseSchema.model_validate(res) for res in result]

    @staticmethod
    def calculate_total_payment(
        db: DbSession,
        reservation_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> CheckoutSummaryResponseSchema:
        reservation: Reservation | None = ReservationRepository.get_reservation_by_id(
            db,
            reservation_id
        )
        if not reservation or reservation.user_id != user_id:
            raise NotFoundException("Reservation not found.")

        ticket_type: TicketType = reservation.ticket_type
        quantity: int = reservation.ticket_quantity
        unit_price: Decimal = ticket_type.price
        total_price: Decimal = unit_price * quantity

        return CheckoutSummaryResponseSchema(
            reservation_id=reservation_id,
            ticket_type=ticket_type.name,
            quantity=quantity,
            unit_price=unit_price,
            total_price=total_price
        )

    @staticmethod
    def purchase_tickets(
        db: DbSession,
        current_user: CurrentUser,
        reservation_id: uuid.UUID,
        payload: PurchaseRequestSchema
    ) -> PurchaseResponseSchema:

        serialized_data: dict[str, Any] = payload.model_dump(
            exclude_unset=True)

        payment_status: DataLookup | None = DataLookupRepository.get_status_by_type(
            db,
            TRANSACTION_PAYMENT_STATUS_TYPE,
            TransactionPaymentStatuses.COMPLETED.value
        )

        if not payment_status:
            raise InternalInvariantError(
                "TransactionPaymentStatuses.COMPLETED.value is missed in the DataLookup."
            )

        serialized_data["payment_status"] = payment_status

        serialized_data["user_id"] = current_user.id

        serialized_data["reservation_id"] = reservation_id

        reservation_status: DataLookup | None = DataLookupRepository.get_status_by_type(
            db,
            RESERVATION_STATUS_TYPE,
            ReservationStatuses.COMPLETED.value
        )

        if not reservation_status:
            raise InternalInvariantError(
                "ReservationStatuses.COMPLETED is missed in the DataLookup."
            )

        sold_ticket_status: DataLookup | None = DataLookupRepository.get_status_by_type(
            db,
            TICKET_STATUS_TYPE,
            TicketStatuses.SOLD.value
        )
        if not sold_ticket_status:
            raise InternalInvariantError(
                "TicketStatuses.SOLD is missed in the DataLookup.")

        with atomic_transaction(db):
            # Lock the reservation so it can't be paid twice, even by two
            # requests carrying different Idempotency-Keys.
            reservation = ReservationRepository.get_reservation_for_update(
                db, reservation_id)
            if not reservation or reservation.user_id != current_user.id:
                raise NotFoundException("Reservation not found.")
            if reservation.status_id == reservation_status.id:
                raise IdempotencyConflictException(
                    "This reservation has already been paid.")
            if (reservation.status.value != ReservationStatuses.CONFIRMED.value
                    or reservation.is_expired):
                raise BadRequestException("This reservation has expired.")

            # The server decides the price; the client only confirms it.
            amount_due = reservation.ticket_type.price * reservation.ticket_quantity
            if payload.amount != amount_due:
                raise BadRequestException(f"Amount must be exactly {amount_due}.")

            instance: Transaction = TransactionRepository.create(
                db, serialized_data)

            db.flush()

            instance.reservation.mark_as_completed(reservation_status)

            TicketRepository.update_ticket_by_reservation_id(
                db,
                reservation_id,
                sold_ticket_status.id
            )

            # Same atomic_transaction as the purchase itself — a completed
            # transaction can never exist without its ledger entries.
            LedgerService.record_purchase(db, instance)
            delivery_ids = WebhookService.record_booking(db, instance)

            db.refresh(instance)
            response = PurchaseResponseSchema.model_validate(instance)

        enqueue_webhooks(delivery_ids)
        return response

    @staticmethod
    def release_expired_reservations(db: DbSession) -> int:
        """Cancels unpaid reservations past expiry and returns their seats."""
        confirmed, canceled = (
            DataLookupRepository.get_status_by_type(
                db, RESERVATION_STATUS_TYPE, status.value)
            for status in (ReservationStatuses.CONFIRMED, ReservationStatuses.CANCELED)
        )
        if not confirmed or not canceled:
            raise InternalInvariantError("Reservation status DataLookup not found.")

        released: list[tuple[uuid.UUID, int]] = []
        event_ids: set[uuid.UUID] = set()
        with atomic_transaction(db):
            for reservation in ReservationRepository.lock_expired(db, confirmed.id):
                TicketRepository.delete_by_reservation_id(db, reservation.id)
                reservation.status = canceled
                event_ids.add(reservation.event_id)
                TicketTypeRepository.release_tickets(
                    db, reservation.ticket_type_id, reservation.ticket_quantity)
                released.append(
                    (reservation.ticket_type_id, reservation.ticket_quantity))

        # Only after the DB commit, so Redis never runs ahead of it.
        for ticket_type_id, quantity in released:
            if StockService.read(ticket_type_id) is not None:
                StockService.increment(ticket_type_id, quantity)

        cache.invalidate(*(event_namespace(e) for e in event_ids))

        return len(released)

    @staticmethod
    def get_transactions(
        db: DbSession,
    ) -> list[TransactionResponseSchema]:
        transactions = TransactionRepository.get_all_transactions(db)

        # TODO: Consider this might be an overhead for large transaction records
        return [TransactionResponseSchema.model_validate(trans) for trans in transactions]
