
"""Creates the scenario: one ticket type with little stock, many buyers.

    docker compose exec -T api python -m loadtests.seed
"""
import json
import os
import uuid
from datetime import datetime

import src.ledger.models  # noqa: F401
from src.account.models import Role, User
from src.auth.services import AuthService
from src.core.db import SessionLocal
from src.event.models.event import Event
from src.event.schemas.ticket import TicketTypeSchema
from src.event.services.ticket_type import TicketTypeService

STOCK = int(os.environ.get("STOCK", 50))
BUYERS = int(os.environ.get("BUYERS", 500))
SCENARIO = "loadtests/scenario.json"


def main() -> None:
    run = uuid.uuid4().hex[:4]
    with SessionLocal() as db:
        role = Role(name="loadtest", code="LT")
        db.add(role)
        db.flush()
        # Tokens are minted directly: hashing 500 passwords and logging in
        # would measure bcrypt, not booking.
        users = [
            User(id=uuid.uuid4(), username=f"{run}{i}",
                 email=f"lt{run}{i}@example.com", role_id=role.id, password="!",
                 email_verified_at=datetime.now())  # booking requires a verified email
            for i in range(BUYERS + 1)
        ]
        db.add_all(users)
        db.flush()
        event = Event(
            name=f"Load test {run}", organizer_id=users[0].id, description="d",
            location="l", venue="v", total_tickets=STOCK,
            start_time="2030-01-01T10:00:00", end_time="2030-01-01T12:00:00")
        db.add(event)
        db.commit()
        ticket_type = TicketTypeService.create_ticket_types(
            db, event.id, TicketTypeSchema(
                name="GA", description="d", price=10, total_tickets=STOCK))
        scenario = {
            "event_id": str(event.id),
            "ticket_type_id": str(ticket_type.id),
            "tokens": [AuthService.create_access_token(u.id) for u in users[1:]],
        }

    with open(SCENARIO, "w") as f:
        json.dump(scenario, f)
    print(f"Seeded {STOCK} tickets and {BUYERS} buyers.")


if __name__ == "__main__":
    main()
