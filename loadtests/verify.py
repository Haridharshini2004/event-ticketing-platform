"""Checks the database after a run. Exits non-zero on any inconsistency.

    docker compose exec -T api python -m loadtests.verify
"""
import json
import sys

from sqlalchemy import case, func, select

import src.ledger.models  # noqa: F401
from loadtests.seed import SCENARIO
from src.core.db import SessionLocal
from src.core.models import DataLookup
from src.event.models.event import Ticket, TicketType
from src.event.models.reservation import Reservation, Transaction
from src.ledger.models import LedgerAccount, LedgerEntry


def main() -> None:
    with open(SCENARIO) as f:
        scenario = json.load(f)
    type_id = scenario["ticket_type_id"]

    with SessionLocal() as db:
        ticket_type = db.get(TicketType, type_id)
        issued = db.scalar(select(func.count(Ticket.id))
                           .where(Ticket.ticket_type_id == type_id))
        sold = db.scalar(
            select(func.count(Ticket.id))
            .join(DataLookup, Ticket.status_id == DataLookup.id)
            .where(Ticket.ticket_type_id == type_id,
                   DataLookup.value == "ticket_status_sold"))
        paid = (select(Transaction.id)
                .join(Reservation, Transaction.reservation_id == Reservation.id)
                .where(Reservation.ticket_type_id == type_id))
        payments = db.scalar(select(func.count()).select_from(paid.subquery()))
        totals = dict(db.execute(
            select(LedgerEntry.direction, func.sum(LedgerEntry.amount))
            .where(LedgerEntry.transaction_id.in_(paid))
            .group_by(LedgerEntry.direction)).all())
        # Running balances (updated concurrently by every purchase) must
        # equal what the entries add up to, for every account.
        signed = case((LedgerEntry.direction == "credit", LedgerEntry.amount), else_=-LedgerEntry.amount)
        sums = select(LedgerEntry.account_id, func.sum(signed).label("total")) \
            .group_by(LedgerEntry.account_id).subquery()
        drifted = db.scalar(select(func.count()).select_from(LedgerAccount).join(
            sums, sums.c.account_id == LedgerAccount.id).where(LedgerAccount.balance != sums.c.total))

    total, remaining = ticket_type.total_tickets, ticket_type.remaining_tickets
    print(f"stock={total} issued={issued} sold={sold} remaining={remaining} "
          f"payments={payments} ledger={ {k: str(v) for k, v in totals.items()} }")
    checks = {
        "no overselling": issued <= total,
        "remaining matches issued": remaining == total - issued,
        "one payment per sold ticket": payments == sold,
        "ledger balances": totals.get("debit") == totals.get("credit"),
        "running balances match entries": drifted == 0,
    }
    for name, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}: {name}")
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
