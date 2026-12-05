import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select

from src.core.db import DbSession
from src.core.exceptions import BadRequestException, NotFoundException
from src.event.models.event import Event
from src.event.models.reservation import Transaction
from src.event.services.event import EventService
from src.webhook.models import Webhook, WebhookDelivery
from src.webhook.schemas import WebhookSchema
from src.webhook.security import check_target_url


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class WebhookService:
    @staticmethod
    def create(db: DbSession, payload: WebhookSchema, user_id: uuid.UUID) -> Webhook:
        if payload.event_id:
            EventService.get_owned_event(db, payload.event_id, user_id)
        try:
            check_target_url(payload.target_url)
        except ValueError as e:
            raise BadRequestException(str(e)) from e

        webhook = Webhook(
            organizer_id=user_id, secret=secrets.token_hex(32),
            **payload.model_dump())
        db.add(webhook)
        db.commit()
        return webhook

    @staticmethod
    def get_owned(db: DbSession, webhook_id: uuid.UUID, user_id: uuid.UUID) -> Webhook:
        webhook = db.get(Webhook, webhook_id)
        if not webhook or webhook.organizer_id != user_id:
            raise NotFoundException("Webhook not found.")
        return webhook

    @staticmethod
    def list_for(db: DbSession, user_id: uuid.UUID, limit: int, offset: int) -> list[Webhook]:
        return list(db.scalars(
            select(Webhook).where(Webhook.organizer_id == user_id)
            .order_by(Webhook.created_at, Webhook.id).limit(limit).offset(offset)))

    @classmethod
    def rotate_secret(
        cls, db: DbSession, webhook_id: uuid.UUID, user_id: uuid.UUID
    ) -> Webhook:
        webhook = cls.get_owned(db, webhook_id, user_id)
        webhook.secret = secrets.token_hex(32)
        db.commit()
        return webhook

    @classmethod
    def deactivate(
        cls, db: DbSession, webhook_id: uuid.UUID, user_id: uuid.UUID
    ) -> None:
        cls.get_owned(db, webhook_id, user_id).is_active = False
        db.commit()

    @classmethod
    def deliveries(
        cls, db: DbSession, webhook_id: uuid.UUID, user_id: uuid.UUID
    ) -> list[WebhookDelivery]:
        cls.get_owned(db, webhook_id, user_id)
        return list(db.scalars(
            select(WebhookDelivery)
            .where(WebhookDelivery.webhook_id == webhook_id)
            .order_by(WebhookDelivery.created_at.desc())
            .limit(100)))

    @staticmethod
    def record_booking(db: DbSession, transaction: Transaction,
                       event_type: str = "booking.completed") -> list[uuid.UUID]:
        """Call inside the purchase transaction; returns delivery ids to
        enqueue once it has committed."""
        reservation = transaction.reservation
        event = db.get(Event, reservation.event_id)
        webhooks = db.scalars(select(Webhook).where(
            Webhook.organizer_id == event.organizer_id,
            Webhook.is_active,
            or_(Webhook.event_id.is_(None), Webhook.event_id == event.id),
        ))
        deliveries = [
            WebhookDelivery(
                webhook_id=webhook.id,
                event_type=event_type,
                payload={
                    "transaction_id": str(transaction.id),
                    "reservation_id": str(reservation.id),
                    "event_id": str(event.id),
                    "quantity": reservation.ticket_quantity,
                    "amount": str(transaction.amount),
                },
                # The sweeper picks it up if the immediate enqueue is lost.
                next_retry_at=utcnow() + timedelta(seconds=60),
            )
            for webhook in webhooks
        ]
        db.add_all(deliveries)
        db.flush()
        return [delivery.id for delivery in deliveries]
