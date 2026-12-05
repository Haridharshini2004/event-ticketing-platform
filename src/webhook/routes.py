import uuid

from fastapi import APIRouter, status

from src.account.dependencies import CurrentUser
from src.core.db import DbSession
from src.core.pagination import Paging
from src.webhook.schemas import (
    DeliveryResponseSchema,
    WebhookResponseSchema,
    WebhookSchema,
    WebhookSecretResponseSchema,
)
from src.webhook.services import WebhookService

router = APIRouter(prefix="/webhooks", tags=["Webhooks"])


@router.post("/", status_code=status.HTTP_201_CREATED)
def create_webhook(
    db: DbSession, payload: WebhookSchema, current_user: CurrentUser
) -> WebhookSecretResponseSchema:
    return WebhookService.create(db, payload, current_user.id)


@router.get("/")
def list_webhooks(
    db: DbSession, current_user: CurrentUser, page: Paging
) -> list[WebhookResponseSchema]:
    return WebhookService.list_for(db, current_user.id, page.limit, page.offset)


@router.post("/{webhook_id}/rotate-secret")
def rotate_secret(
    db: DbSession, webhook_id: uuid.UUID, current_user: CurrentUser
) -> WebhookSecretResponseSchema:
    return WebhookService.rotate_secret(db, webhook_id, current_user.id)


@router.delete("/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_webhook(
    db: DbSession, webhook_id: uuid.UUID, current_user: CurrentUser
) -> None:
    WebhookService.deactivate(db, webhook_id, current_user.id)


@router.get("/{webhook_id}/deliveries")
def list_deliveries(
    db: DbSession, webhook_id: uuid.UUID, current_user: CurrentUser
) -> list[DeliveryResponseSchema]:
    return WebhookService.deliveries(db, webhook_id, current_user.id)
