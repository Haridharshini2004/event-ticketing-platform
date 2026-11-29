import uuid
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.models import AbstractBaseModel


class LedgerAccount(AbstractBaseModel):
    """A customer/organizer account is identified by (owner_type, owner_id).
    The platform's own accounts (clearing, revenue) have no owner_id and
    are identified by `name` instead — there's exactly one of each,
    looked up/created lazily by LedgerRepository.get_or_create_account."""

    __tablename__ = "ledger_accounts"

    __table_args__ = (
        CheckConstraint(
            "owner_type IN ('customer', 'organizer', 'platform')",
            name="ck_ledger_account_owner_type",
        ),
        UniqueConstraint(
            "owner_type", "owner_id", "name",
            name="uq_ledger_account_identity",
            postgresql_nulls_not_distinct=True,
        ),
    )

    owner_type: Mapped[str] = mapped_column(String(20), nullable=False)

    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(), nullable=True)

    name: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Running balance, updated in the same statement that posts an entry, so
    # reading it is O(1). (Summing entries made every purchase O(history).)
    balance: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0"), server_default="0")

    entries: Mapped[list["LedgerEntry"]] = relationship(back_populates="account")

    def __repr__(self) -> str:
        return f"LedgerAccount({self.owner_type}:{self.owner_id or self.name})"


class LedgerEntry(AbstractBaseModel):
    """One leg of a double-entry posting. Every transaction's debit and
    credit legs are written in the same DB transaction (LedgerService),
    so entries for a given transaction_id always sum to zero."""

    __tablename__ = "ledger_entries"

    __table_args__ = (
        CheckConstraint(
            "direction IN ('debit', 'credit')", name="ck_ledger_entry_direction"
        ),
        Index("ix_ledger_entries_account_id", "account_id"),
        Index("ix_ledger_entries_transaction_id", "transaction_id"),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("ledger_accounts.id"), nullable=False
    )

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("transactions.id"), nullable=False
    )

    direction: Mapped[str] = mapped_column(String(10), nullable=False)

    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    balance_after: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    account: Mapped["LedgerAccount"] = relationship(back_populates="entries")

    def __repr__(self) -> str:
        return f"LedgerEntry({self.direction} {self.amount})"
