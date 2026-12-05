import uuid

from fastapi import APIRouter

from src.account.dependencies import CurrentUser
from src.core.db import DbSession
from src.core.pagination import Paging
from src.ledger.schemas import (
    LedgerAccountBalanceResponseSchema,
    LedgerEntryResponseSchema,
    PayoutResponseSchema,
)
from src.ledger.services import LedgerService

router = APIRouter(prefix="/ledger", tags=["Ledger"])


@router.get("/accounts/{account_id}/balance")
def get_account_balance(
    db: DbSession, account_id: uuid.UUID, current_user: CurrentUser
) -> LedgerAccountBalanceResponseSchema:
    balance = LedgerService.get_balance(db, account_id, current_user.id)
    return LedgerAccountBalanceResponseSchema(account_id=account_id, balance=balance)


@router.get("/accounts/{account_id}/entries")
def get_account_entries(
    db: DbSession, account_id: uuid.UUID, current_user: CurrentUser, page: Paging
) -> list[LedgerEntryResponseSchema]:
    """Oldest first, paged."""
    return LedgerService.get_entries(db, account_id, current_user.id, page.limit, page.offset)


@router.post("/events/{event_id}/payouts")
def settle_event_payout(
    db: DbSession, event_id: uuid.UUID, current_user: CurrentUser
) -> PayoutResponseSchema:
    return LedgerService.settle_organizer_payout(db, event_id, current_user.id)
