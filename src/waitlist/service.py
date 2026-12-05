"""Waitlist for sold-out ticket types, and the day-before event reminder."""
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, tuple_, update

from src.account.models import User
from src.core.db import DbSession
from src.core.exceptions import BadRequestException, NotFoundException
from src.event.enums import ReservationStatuses
from src.event.models.event import Event, TicketType
from src.event.models.reservation import Reservation
from src.notify import email
from src.waitlist.models import WaitlistEntry


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class WaitlistService:
    @staticmethod
    def join(db: DbSession, event_id: uuid.UUID, ticket_type_id: uuid.UUID, user_id: uuid.UUID) -> int:
        ticket_type = db.scalar(select(TicketType).where(
            TicketType.id == ticket_type_id, TicketType.event_id == event_id))
        if not ticket_type:
            raise NotFoundException("Ticket type not found.")
        if ticket_type.remaining_tickets > 0:
            raise BadRequestException("Tickets are still available; book now instead.")
        entry = db.scalar(select(WaitlistEntry).where(
            WaitlistEntry.ticket_type_id == ticket_type_id, WaitlistEntry.user_id == user_id))
        if entry:
            entry.notified_at = None  # re-arm after a notification
        else:
            db.add(WaitlistEntry(event_id=event_id, ticket_type_id=ticket_type_id, user_id=user_id))
        db.commit()
        return WaitlistService.position(db, ticket_type_id, user_id)

    @staticmethod
    def position(db: DbSession, ticket_type_id: uuid.UUID, user_id: uuid.UUID) -> int:
        """1-based place among people not yet notified; 0 if not waiting."""
        waiting = (WaitlistEntry.ticket_type_id == ticket_type_id,
                   WaitlistEntry.notified_at.is_(None))
        mine = db.execute(select(WaitlistEntry.created_at, WaitlistEntry.id)
                          .where(*waiting, WaitlistEntry.user_id == user_id)).first()
        if not mine:
            return 0
        return db.scalar(select(func.count()).select_from(WaitlistEntry).where(
            *waiting, tuple_(WaitlistEntry.created_at, WaitlistEntry.id) <= tuple_(*mine)))

    @staticmethod
    def leave(db: DbSession, ticket_type_id: uuid.UUID, user_id: uuid.UUID) -> None:
        entry = db.scalar(select(WaitlistEntry).where(
            WaitlistEntry.ticket_type_id == ticket_type_id, WaitlistEntry.user_id == user_id))
        if entry:
            db.delete(entry)
            db.commit()

    @staticmethod
    def notify_released(db: DbSession, ticket_type_id: uuid.UUID, count: int) -> int:
        """Emails the `count` longest-waiting people. SKIP LOCKED lets two
        workers run this at once without emailing anyone twice."""
        ticket_type = db.get(TicketType, ticket_type_id)
        event = db.get(Event, ticket_type.event_id) if ticket_type else None
        if not event or event.canceled_at or event.starts_at <= _now():
            return 0  # seats freed by a cancelled or past event aren't for sale
        entries = db.scalars(
            select(WaitlistEntry).where(WaitlistEntry.ticket_type_id == ticket_type_id,
                                        WaitlistEntry.notified_at.is_(None))
            .order_by(WaitlistEntry.created_at, WaitlistEntry.id)
            .limit(count).with_for_update(skip_locked=True)).all()
        if not entries:
            db.rollback()
            return 0
        recipients = []
        for entry in entries:
            entry.notified_at = _now()
            recipients.append(db.get(User, entry.user_id).email)
        db.commit()
        for to in recipients:  # after commit: a crash can't re-send to the same people
            email.send(to, f"Tickets available: {event.name}",
                       f"{ticket_type.name} tickets for {event.name} just became available.\n"
                       f"They're first come, first served: {email.event_link(event.id)}\n")
        return len(recipients)


class ReminderService:
    @staticmethod
    def send_due(db: DbSession, within_hours: int = 24) -> int:
        """Emails ticket holders of events starting within `within_hours`.
        Each event is claimed with one conditional UPDATE, so overlapping
        runs can't both send its reminders."""
        now = _now()
        due = db.scalars(select(Event.id).where(
            Event.starts_at > now, Event.starts_at <= now + timedelta(hours=within_hours),
            Event.reminder_sent_at.is_(None), Event.canceled_at.is_(None))).all()
        sent = 0
        for event_id in due:
            claimed = db.execute(update(Event).where(Event.id == event_id, Event.reminder_sent_at.is_(None))
                                 .values(reminder_sent_at=now))
            db.commit()
            if claimed.rowcount != 1:
                continue
            event = db.get(Event, event_id)
            holders = db.execute(
                select(User.email, Reservation.ticket_quantity)
                .join(Reservation, Reservation.user_id == User.id)
                .where(Reservation.event_id == event_id,
                       Reservation.status.has(value=ReservationStatuses.COMPLETED.value))).all()
            for to, quantity in holders:
                email.send(to, f"Tomorrow: {event.name}",
                           f"Reminder: {event.name} starts {event.start_time:%a %d %b, %I:%M %p} "
                           f"({event.timezone}) at {event.venue}, {event.location}.\n"
                           f"You have {quantity} ticket(s). Open My tickets for your QR pass: "
                           f"{email.event_link(event.id)}\n")
                sent += 1
        return sent
