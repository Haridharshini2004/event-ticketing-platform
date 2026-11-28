from uuid import UUID

from sqlalchemy import Date, cast, func, select

from src.core.db import DbSession
from src.core.models import DataLookup
from src.event.enums import TicketStatuses, TransactionPaymentStatuses
from src.event.models.event import Ticket, TicketType
from src.event.models.reservation import Reservation, Transaction


class AnalyticsRepository:
    """Revenue and ticket counts are aggregated separately: joining tickets to
    transactions directly would count each amount once per ticket."""

    @staticmethod
    def _completed_transactions(event_id: UUID, *columns):
        return (
            select(*columns)
            .select_from(Transaction)
            .join(Reservation, Transaction.reservation_id == Reservation.id)
            .join(DataLookup, Transaction.payment_status_id == DataLookup.id)
            .where(
                Reservation.event_id == event_id,
                DataLookup.value == TransactionPaymentStatuses.COMPLETED.value,
            )
        )

    @classmethod
    def revenue_by_ticket_type(cls, db: DbSession, event_id: UUID) -> dict:
        query = cls._completed_transactions(
            event_id, Reservation.ticket_type_id, func.sum(Transaction.amount)
        ).group_by(Reservation.ticket_type_id)
        return dict(db.execute(query).all())

    @staticmethod
    def sales_by_ticket_type(db: DbSession, event_id: UUID):
        sold = (
            select(Ticket.ticket_type_id, func.count(Ticket.id).label("sold"))
            .join(DataLookup, Ticket.status_id == DataLookup.id)
            .where(
                Ticket.event_id == event_id,
                DataLookup.value == TicketStatuses.SOLD.value,
            )
            .group_by(Ticket.ticket_type_id)
            .subquery()
        )
        return db.execute(
            select(
                TicketType.id,
                TicketType.name,
                TicketType.total_tickets,
                func.coalesce(sold.c.sold, 0).label("sold"),
            )
            .outerjoin(sold, sold.c.ticket_type_id == TicketType.id)
            .where(TicketType.event_id == event_id)
            .order_by(TicketType.name)
        ).all()

    @classmethod
    def daily_revenue(cls, db: DbSession, event_id: UUID):
        day = cast(Transaction.transaction_date, Date)
        revenue = func.sum(Transaction.amount)
        return db.execute(
            cls._completed_transactions(
                event_id,
                day.label("day"),
                revenue.label("revenue"),
                # Window over the grouped rows: running total by day.
                func.sum(revenue).over(order_by=day).label("cumulative_revenue"),
            )
            .group_by(day)
            .order_by(day)
        ).all()
