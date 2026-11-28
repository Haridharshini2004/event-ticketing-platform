from typing import Any
from uuid import UUID

from sqlalchemy import ScalarResult, select

from src.core.db import DbSession
from src.event.models.reservation import Reservation, Transaction


class TransactionRepository:
    """A Repository class for handling Data access and Manipulation logic.
    It helps to separate Data related logic from the service
    and also avoids direct interaction to data store.
    """

    @staticmethod
    def create(db: DbSession, serialized_data: dict[str, Any]) -> Transaction:
        """A method for creating a Transaction instance.

        Args:
            db (DbSession): Database session dependancy.
            serialized_data (dict[str, Any]): a validated payload data.

        Returns:
            Transaction: An instance of a transaction
            which is added to the session but not commited yet.
        """
        instance = Transaction(**serialized_data)

        db.add(instance)

        return instance

    @staticmethod
    def get_all_transactions(
        db: DbSession,
    ) -> ScalarResult[Transaction]:
        # returning the generator as is to benefit from it's laziness
        # since we're doing looping inside the caller.
        return db.scalars(
            select(Transaction)
        )

    @staticmethod
    def get_completed_transactions_for_event(
        db: DbSession,
        event_id: UUID,
        payment_status_id: UUID,
    ) -> list[Transaction]:
        return list(db.scalars(
            select(Transaction)
            .join(Reservation, Transaction.reservation_id == Reservation.id)
            .where(
                Reservation.event_id == event_id,
                Transaction.payment_status_id == payment_status_id,
            )
        ))
