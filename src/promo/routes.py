import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from src.account.dependencies import CurrentUser
from src.audit import service as audit
from src.core.db import DbSession
from src.core.exceptions import NotFoundException
from src.core.pagination import Paging
from src.event.models.event import TicketType
from src.event.services.event import EventService
from src.promo.models import PromoCode
from src.promo.service import PromoService, discount_for

router = APIRouter(prefix="/events/{event_id}/promo_codes", tags=["Promo codes"])


class PromoCreateSchema(BaseModel):
    code: str = Field(min_length=3, max_length=30, pattern=r"^[A-Za-z0-9_-]+$")
    percent_off: int = Field(ge=1, le=90)
    max_uses: int = Field(ge=1, le=100_000)
    expires_at: datetime | None = None


class PromoSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    code: str
    percent_off: int
    max_uses: int
    used_count: int
    expires_at: datetime | None


class PromoQuoteSchema(BaseModel):
    code: str
    percent_off: int
    subtotal: Decimal
    discount: Decimal
    total: Decimal


@router.post("/", status_code=status.HTTP_201_CREATED)
def create_promo(db: DbSession, event_id: uuid.UUID, payload: PromoCreateSchema,
                 current_user: CurrentUser) -> PromoSchema:
    """Organizer only."""
    EventService.get_owned_event(db, event_id, current_user.id)
    promo = PromoService.create(db, event_id, payload.code, payload.percent_off,
                                payload.max_uses, payload.expires_at)
    audit.record(db, "promo.created", actor_id=current_user.id, target_type="promo_code",
                 target_id=promo.id, details={"code": promo.code, "percent_off": promo.percent_off},
                 commit=True)
    return promo


@router.get("/")
def list_promos(db: DbSession, event_id: uuid.UUID, current_user: CurrentUser,
                page: Paging) -> list[PromoSchema]:
    """Organizer only: codes with live usage."""
    EventService.get_owned_event(db, event_id, current_user.id)
    return db.scalars(select(PromoCode).where(PromoCode.event_id == event_id)
                      .order_by(PromoCode.created_at, PromoCode.id)
                      .limit(page.limit).offset(page.offset)).all()


@router.get("/{code}/quote")
def quote(db: DbSession, event_id: uuid.UUID, code: str, current_user: CurrentUser,
          ticket_type_id: uuid.UUID, quantity: int = Query(ge=1, le=10)) -> PromoQuoteSchema:
    """Preview a discount before booking. Doesn't claim a use."""
    ticket_type = db.scalar(select(TicketType).where(
        TicketType.id == ticket_type_id, TicketType.event_id == event_id))
    if not ticket_type:
        raise NotFoundException("Ticket type not found.")
    promo = PromoService.find_valid(db, event_id, code)
    subtotal = ticket_type.price * quantity
    discount = discount_for(subtotal, promo.percent_off)
    return PromoQuoteSchema(code=promo.code, percent_off=promo.percent_off,
                            subtotal=subtotal, discount=discount, total=subtotal - discount)
