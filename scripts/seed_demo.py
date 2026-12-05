"""Fills an empty database with realistic demo data: an organizer, a few
attendees, upcoming events with ticket types, and some paid bookings made
through the real booking and payment code (so stock, tickets and the ledger
are all consistent).

    docker compose exec api python -m scripts.seed_demo

Safe to re-run: existing demo users and events are left alone.
Logins (password demo12345): organizer@demo.com, priya@demo.com
"""
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select

import src.event.models.reservation  # noqa: F401  (registers mappers)
import src.ledger.models  # noqa: F401
import src.payment.models  # noqa: F401
import src.webhook.models  # noqa: F401
from src.account.models import Role, User
from src.account.services import UserService
from src.core import cache
from src.core.config import settings
from src.core.db import SessionLocal
from src.event.cache_keys import EVENT_LIST, event_namespace
from src.event.models.event import Event
from src.event.schemas.reservation import PurchaseRequestSchema, ReservationSchema
from src.event.schemas.ticket import TicketTypeSchema
from src.event.services.image import EventImageService
from src.event.services.reservation import ReservationService
from src.event.services.seating import SeatingService
from src.event.services.ticket_type import TicketTypeService

IMAGES = Path(__file__).parent / "demo_images"  # credits in CREDITS.md
PASSWORD = "demo12345"  # nosec B105 - published demo login, demo data only
ORGANIZER = ("organizer", "organizer@demo.com", "ORG")
ATTENDEES = [("priya", "priya@demo.com"), ("arjun", "arjun@demo.com"),
             ("meera", "meera@demo.com"), ("karthik", "karthik@demo.com")]

now = datetime.now().replace(minute=0, second=0, microsecond=0)
EVENTS = [
    {
        "name": "Sunburn Arena: Chennai",
        "image": "festival.jpg",
        "description": "A night of electronic music with three headline DJs.\n"
                       "Gates open at 5 PM. 18+ only.",
        "venue": "YMCA Grounds", "location": "Chennai", "days": 21, "hours": 6,
        "high_demand": True,
        "types": [("Early Bird", "Limited first release", "1499", 150),
                  ("General", "Standing", "1999", 600),
                  ("VIP", "Lounge access and fast-track entry", "4999", 80)],
        "sales": [("priya", 1, 2), ("arjun", 0, 4), ("meera", 2, 1), ("karthik", 1, 3)],
    },
    {
        "name": "Stand-up Comedy Night",
        "image": "comedy.jpg",
        "description": "Five comics, one mic, zero chill. Recommended for 16+.",
        "venue": "Phoenix Marketcity Auditorium", "location": "Bengaluru",
        "days": 9, "hours": 2,
        "types": [("Standard", "Rows F-Z", "599", 200), ("Premium", "Rows A-E", "999", 60)],
        "sales": [("priya", 1, 2), ("meera", 0, 3)],
        "seated": {1: (5, 12)},  # Premium: rows A-E, 12 seats each
    },
    {
        "name": "Carnatic Music Festival",
        "image": "classical.jpg",
        "description": "Three evenings of classical Carnatic music by acclaimed artists.",
        "venue": "Music Academy", "location": "Chennai", "days": 34, "hours": 3,
        "types": [("Balcony", "Upper level", "300", 300), ("Hall", "Ground floor", "750", 200)],
        "sales": [("karthik", 1, 2)],
    },
    {
        "name": "PyCon India Meetup",
        "image": "tech-talk.jpg",
        "description": "Talks on FastAPI, async Python and data engineering, "
                       "followed by networking.",
        "venue": "NIMHANS Convention Centre", "location": "Bengaluru",
        "days": 14, "hours": 8,
        "types": [("Student", "Valid student ID required", "199", 100),
                  ("Professional", "Includes lunch", "799", 250)],
        "sales": [("arjun", 1, 1), ("priya", 1, 1)],
    },
    {
        "name": "Mumbai Food Truck Festival",
        "image": "food-truck.jpg",
        "description": "40+ food trucks, live bands and a craft beverage garden.",
        "venue": "MMRDA Grounds, BKC", "location": "Mumbai", "days": 27, "hours": 10,
        "types": [("Day Pass", "Entry for one day", "349", 1000)],
        "sales": [],
    },
]


def get_or_create_user(db, username, email, role_code) -> User:
    user = db.scalar(select(User).where(User.email == email))
    if user:
        return user
    role = db.scalar(select(Role).where(Role.code == role_code))
    if db.scalar(select(User).where(User.username == username)):
        username = f"{username[:7]}{uuid.uuid4().hex[:3]}"  # name taken
    user = User(username=username, email=email, role_id=role.id,
                email_verified_at=datetime.now(),
                password=UserService.get_password_hash(PASSWORD))
    db.add(user)
    db.commit()
    return user


def attach_photo(db, event_id, organizer_id, filename: str) -> None:
    """Goes through the real upload path (validation, re-encode, storage)."""
    data = (IMAGES / filename).read_bytes()
    EventImageService.upload(db, event_id, organizer_id, data)


def main() -> None:
    if settings.PAYMENT_PROVIDER != "fake":
        raise SystemExit("Seed demo data with PAYMENT_PROVIDER=fake; it records payments directly.")
    with SessionLocal() as db:
        organizer = get_or_create_user(db, *ORGANIZER)
        buyers = {name: get_or_create_user(db, name, email, "ATT")
                  for name, email in ATTENDEES}

        for spec in EVENTS:
            existing = db.scalar(select(Event).where(
                Event.name == spec["name"], Event.organizer_id == organizer.id))
            if existing:
                if not existing.image_key:
                    attach_photo(db, existing.id, organizer.id, spec["image"])
                    print(f"exists, photo added: {spec['name']}")
                else:
                    print(f"exists: {spec['name']}")
                continue
            start = now + timedelta(days=spec["days"])
            event = Event(
                name=spec["name"], description=spec["description"],
                venue=spec["venue"], location=spec["location"],
                organizer_id=organizer.id,
                total_tickets=sum(t[3] for t in spec["types"]),
                start_time=start.replace(hour=18),
                timezone="Asia/Kolkata",
                end_time=start.replace(hour=18) + timedelta(hours=spec["hours"]),
                high_demand=False,  # set after the seed purchases below
            )
            db.add(event)
            db.commit()
            types = [
                TicketTypeService.create_ticket_types(db, event.id, TicketTypeSchema(
                    name=name, description=desc, price=Decimal(price), total_tickets=qty))
                for name, desc, price, qty in spec["types"]
            ]
            for type_index, (rows, per_row) in spec.get("seated", {}).items():
                SeatingService.create_layout(db, event.id, types[type_index].id, rows, per_row)
            for buyer_name, type_index, quantity in spec["sales"]:
                buyer = SimpleNamespace(id=buyers[buyer_name].id)
                ticket_type = types[type_index]
                seat_ids = None
                if type_index in spec.get("seated", {}):
                    free = [seat["id"] for section in SeatingService.seat_map(db, event.id)
                            if section["ticket_type_id"] == ticket_type.id
                            for seat in section["seats"] if seat["available"]]
                    seat_ids = free[4:4 + quantity]  # middle of row A
                reservation = ReservationService.create_reservations(
                    db, event.id, buyer,
                    ReservationSchema(ticket_quantity=quantity, ticket_type_id=ticket_type.id,
                                      seat_ids=seat_ids))
                ReservationService.purchase_tickets(
                    db, buyer, reservation.id, PurchaseRequestSchema(
                        payment_method="card", amount=ticket_type.price * quantity))
            attach_photo(db, event.id, organizer.id, spec["image"])
            if spec.get("high_demand"):
                event = db.get(Event, event.id)
                event.high_demand = True
                db.commit()
                cache.invalidate(EVENT_LIST, event_namespace(event.id))
            print(f"created: {spec['name']} ({len(spec['sales'])} bookings)")

    print(f"\nDone. Log in with organizer@demo.com or priya@demo.com, password {PASSWORD}")


if __name__ == "__main__":
    main()
