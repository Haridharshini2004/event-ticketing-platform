import uuid
from datetime import date
from decimal import Decimal

from pydantic import BaseModel


class TicketTypeStatsSchema(BaseModel):
    ticket_type_id: uuid.UUID
    name: str
    total_tickets: int
    sold: int
    sell_through_rate: float
    revenue: Decimal


class DailyRevenueSchema(BaseModel):
    day: date
    revenue: Decimal
    cumulative_revenue: Decimal


class EventAnalyticsSchema(BaseModel):
    event_id: uuid.UUID
    revenue: Decimal
    attendance: int
    sell_through_rate: float
    ticket_types: list[TicketTypeStatsSchema]
    daily: list[DailyRevenueSchema]
