import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class LedgerEntryResponseSchema(BaseModel):
    id: uuid.UUID
    transaction_id: uuid.UUID
    direction: str
    amount: Decimal
    balance_after: Decimal
    created_at: datetime

    model_config: ConfigDict = {"from_attributes": True}


class LedgerAccountBalanceResponseSchema(BaseModel):
    account_id: uuid.UUID
    balance: Decimal


class PayoutResponseSchema(BaseModel):
    event_id: uuid.UUID
    settled_transaction_count: int
    total_payout_amount: Decimal
    total_platform_fee: Decimal
