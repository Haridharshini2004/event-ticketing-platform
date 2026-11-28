"""Audit trail for security- and money-relevant actions.

record() adds the row to the caller's session, so an action and its audit
entry commit (or roll back) together: there's never a refund without its
record, or a record of a refund that didn't happen. For actions with no other
write (a failed login), pass commit=True.

Never put secrets in `details` (passwords, tokens, full card data).
"""
import uuid
from contextvars import ContextVar

from src.audit.models import AuditEvent
from src.core.db import DbSession
from src.core.middleware import get_request_id

# Set per request by CorrelationIdMiddleware.
client_ip_var: ContextVar[str | None] = ContextVar("client_ip", default=None)
user_agent_var: ContextVar[str | None] = ContextVar("user_agent", default=None)


def record(db: DbSession, action: str, *, actor_id: uuid.UUID | None = None,
           target_type: str | None = None, target_id=None,
           details: dict | None = None, commit: bool = False) -> None:
    request_id = get_request_id()
    db.add(AuditEvent(
        action=action, actor_id=actor_id, target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        ip_address=client_ip_var.get(), user_agent=(user_agent_var.get() or "")[:300] or None,
        request_id=None if request_id == "-" else request_id,
        details=details,
    ))
    if commit:
        db.commit()
