"""Your data: export it, or delete your account (GDPR / India's DPDP Act).

Deletion anonymizes instead of erasing rows: payments, refunds and the
ledger are financial records that must be kept, and erasing the user row
would break them. Everything that identifies the person goes: email,
username, password, two-factor secret, sessions, tokens, waitlists. The
financial history stays attached to an anonymous id.
"""
import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select, update

from src.account.models import User
from src.account.services import UserService, bcrypt_context
from src.audit import service as audit
from src.audit.models import AuditEvent
from src.auth.models import EmailVerificationToken, MfaRecoveryCode, PasswordResetToken, RefreshToken
from src.auth.sessions import SessionService
from src.core.db import DbSession
from src.core.exceptions import BadRequestException
from src.event.enums import ReservationStatuses
from src.event.models.event import Event
from src.event.models.reservation import Reservation, Transaction
from src.waitlist.models import WaitlistEntry


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


class PrivacyService:
    @staticmethod
    def export(db: DbSession, user_id: uuid.UUID) -> dict:
        user = db.get(User, user_id)
        bookings = db.scalars(select(Reservation).where(Reservation.user_id == user_id)
                              .order_by(Reservation.created_at)).all()
        payments = db.scalars(select(Transaction).where(Transaction.user_id == user_id)
                              .order_by(Transaction.created_at)).all()
        activity = db.scalars(select(AuditEvent).where(AuditEvent.actor_id == user_id)
                              .order_by(AuditEvent.created_at)).all()
        sessions = db.scalars(select(RefreshToken).where(RefreshToken.user_id == user_id)
                              .order_by(RefreshToken.created_at)).all()
        organized = db.scalars(select(Event).where(Event.organizer_id == user_id)).all()
        return {
            "exported_at": _iso(_now()),
            "profile": {"id": str(user.id), "username": user.username, "email": user.email,
                        "role": user.role.name, "created_at": _iso(user.created_at),
                        "email_verified_at": _iso(user.email_verified_at),
                        "two_factor_enabled": user.totp_enabled_at is not None},
            "bookings": [{"id": str(r.id), "event": r.event.name, "ticket_type": r.ticket_type.name,
                          "quantity": r.ticket_quantity, "status": r.status.value,
                          "discount": str(r.discount_amount), "booked_at": _iso(r.created_at),
                          "checked_in_at": _iso(r.checked_in_at)} for r in bookings],
            "payments": [{"id": str(t.id), "amount": str(t.amount), "method": t.payment_method,
                          "status": t.payment_status.value, "paid_at": _iso(t.transaction_date),
                          "refunded_at": _iso(t.refunded_at)} for t in payments],
            "events_organized": [{"id": str(e.id), "name": e.name, "start_time": _iso(e.start_time)}
                                 for e in organized],
            "sign_ins": [{"device": s.user_agent, "ip_address": s.ip_address,
                          "at": _iso(s.created_at)} for s in sessions],
            "security_activity": [{"action": a.action, "ip_address": a.ip_address,
                                   "at": _iso(a.created_at)} for a in activity],
        }

    @staticmethod
    def delete_account(db: DbSession, user_id: uuid.UUID, password: str) -> None:
        user = db.get(User, user_id)
        if not bcrypt_context.verify(password, user.password):
            raise BadRequestException("Password is incorrect.")
        now = _now()
        upcoming_tickets = db.scalar(
            select(Reservation.id).join(Event, Event.id == Reservation.event_id)
            .where(Reservation.user_id == user_id, Event.start_time > now, Event.canceled_at.is_(None),
                   Reservation.checked_in_at.is_(None),
                   Reservation.status.has(value=ReservationStatuses.COMPLETED.value)).limit(1))
        if upcoming_tickets:
            raise BadRequestException(
                "You have tickets for upcoming events. Cancel or transfer them first.")
        live_events = db.scalar(select(Event.id).where(
            Event.organizer_id == user_id, Event.end_time > now, Event.canceled_at.is_(None)).limit(1))
        if live_events:
            raise BadRequestException("You organize upcoming events. Cancel them first.")

        for model in (RefreshToken, PasswordResetToken, EmailVerificationToken, MfaRecoveryCode,
                      WaitlistEntry):
            db.execute(delete(model).where(model.user_id == user_id))
        # Unpaid holds: release their seats through the normal path.
        db.execute(update(Reservation).where(
            Reservation.user_id == user_id,
            Reservation.status.has(value=ReservationStatuses.CONFIRMED.value))
            .values(expires_at=now))

        tag = user.id.hex[:8]
        user.email = f"del-{user.id.hex[:20]}@deleted.invalid"  # fits String(50); unique per id
        user.username = f"del_{tag[:6]}"
        user.password = UserService.get_password_hash(secrets.token_urlsafe(32))  # unusable
        user.is_active = False
        user.email_verified_at = None
        user.totp_secret_enc = user.totp_enabled_at = user.totp_last_step = None
        user.token_version += 1  # every access token dies now
        # Keep the event (it proves the deletion happened), drop personal data
        # from this user's own audit trail.
        db.execute(update(AuditEvent).where(AuditEvent.actor_id == user_id)
                   .values(ip_address=None, user_agent=None, details=None))
        audit.record(db, "account.deleted", actor_id=user_id)
        db.commit()

        from src.event.services.reservation import ReservationService
        ReservationService.release_expired_reservations(db)  # frees the released holds' seats
        SessionService.end_all(db, user_id)
