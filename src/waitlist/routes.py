import uuid

from fastapi import APIRouter, status
from pydantic import BaseModel

from src.account.dependencies import CurrentUser
from src.core.db import DbSession
from src.waitlist.service import WaitlistService

router = APIRouter(prefix="/events/{event_id}/ticket_types/{ticket_type_id}/waitlist", tags=["Waitlist"])


class WaitlistStatusSchema(BaseModel):
    waiting: bool
    position: int


@router.post("")
def join_waitlist(db: DbSession, event_id: uuid.UUID, ticket_type_id: uuid.UUID,
                  current_user: CurrentUser) -> WaitlistStatusSchema:
    """Sold out? Get an email when tickets come back (first come, first served)."""
    position = WaitlistService.join(db, event_id, ticket_type_id, current_user.id)
    return WaitlistStatusSchema(waiting=True, position=position)


@router.get("")
def waitlist_status(db: DbSession, event_id: uuid.UUID, ticket_type_id: uuid.UUID,
                    current_user: CurrentUser) -> WaitlistStatusSchema:
    position = WaitlistService.position(db, ticket_type_id, current_user.id)
    return WaitlistStatusSchema(waiting=position > 0, position=position)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def leave_waitlist(db: DbSession, event_id: uuid.UUID, ticket_type_id: uuid.UUID,
                   current_user: CurrentUser) -> None:
    WaitlistService.leave(db, ticket_type_id, current_user.id)
