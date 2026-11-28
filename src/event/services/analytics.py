from decimal import Decimal
from uuid import UUID

from src.core.db import DbSession
from src.event.repositories.analytics import AnalyticsRepository
from src.event.schemas.analytics import (
    DailyRevenueSchema,
    EventAnalyticsSchema,
    TicketTypeStatsSchema,
)
from src.event.services.event import EventService


def _rate(sold: int, total: int) -> float:
    return round(sold / total, 4) if total else 0.0


class AnalyticsService:
    @staticmethod
    def for_event(db: DbSession, event_id: UUID, user_id: UUID) -> EventAnalyticsSchema:
        EventService.get_owned_event(db, event_id, user_id)
        revenue = AnalyticsRepository.revenue_by_ticket_type(db, event_id)
        stats = [
            TicketTypeStatsSchema(
                ticket_type_id=row.id, name=row.name,
                total_tickets=row.total_tickets, sold=row.sold,
                sell_through_rate=_rate(row.sold, row.total_tickets),
                revenue=revenue.get(row.id, Decimal("0.00")),
            )
            for row in AnalyticsRepository.sales_by_ticket_type(db, event_id)
        ]
        sold = sum(s.sold for s in stats)
        return EventAnalyticsSchema(
            event_id=event_id,
            revenue=sum((s.revenue for s in stats), Decimal("0.00")),
            attendance=sold,
            sell_through_rate=_rate(sold, sum(s.total_tickets for s in stats)),
            ticket_types=stats,
            daily=[
                DailyRevenueSchema(**row._mapping)
                for row in AnalyticsRepository.daily_revenue(db, event_id)
            ],
        )
