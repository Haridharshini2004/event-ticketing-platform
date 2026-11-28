import uuid
from datetime import datetime

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from src.account.dependencies import CurrentUser, SuperUser
from src.audit.models import AuditEvent
from src.core.db import DbSession
from src.core.pagination import Paging

router = APIRouter(tags=["Audit"])


class AuditEventSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    created_at: datetime
    action: str
    actor_id: uuid.UUID | None
    target_type: str | None
    target_id: str | None
    ip_address: str | None
    user_agent: str | None
    request_id: str | None
    details: dict | None


@router.get("/admin/audit")
def list_audit_events(
    db: DbSession, _: SuperUser, page: Paging,
    action: str | None = Query(
        None, max_length=60, description="Exact action, or a prefix ending in '.' e.g. 'auth.'"),
    actor_id: uuid.UUID | None = None,
) -> list[AuditEventSchema]:
    """Admin only. Newest first."""
    query = select(AuditEvent)
    if action:
        query = query.where(AuditEvent.action.startswith(action) if action.endswith(".")
                            else AuditEvent.action == action)
    if actor_id:
        query = query.where(AuditEvent.actor_id == actor_id)
    return db.scalars(query.order_by(AuditEvent.created_at.desc(), AuditEvent.id)
                      .limit(page.limit).offset(page.offset)).all()


@router.get("/auth/activity")
def my_security_activity(db: DbSession, current_user: CurrentUser) -> list[AuditEventSchema]:
    """Your recent sign-ins and account changes, to spot anything that
    wasn't you."""
    return db.scalars(
        select(AuditEvent)
        .where(AuditEvent.actor_id == current_user.id, AuditEvent.action.startswith("auth."))
        .order_by(AuditEvent.created_at.desc()).limit(20)).all()
