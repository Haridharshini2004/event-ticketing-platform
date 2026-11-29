import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, status
from fastapi.responses import JSONResponse

from src.account.dependencies import CurrentUser, SuperUser
from src.account.schemas import (
    ChangePasswordSchema,
    DeleteAccountSchema,
    UpdateUserSchema,
    UserResponseSchema,
    UserSchema,
)
from src.account.services import UserService
from src.core import rate_limit
from src.core.db import DbSession
from src.core.exceptions import NotFoundException
from src.core.pagination import Paging

router = APIRouter(prefix="/users", tags=["Account"])

EXPORTS = rate_limit.Limit("export", limit=5, window_seconds=60 * 60)


@router.post(
    "/",
    response_model=UserResponseSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit.per_ip(rate_limit.SIGNUP))],
)
def create_user(
    db: DbSession, user: UserSchema, background: BackgroundTasks,
) -> UserResponseSchema:
    """
    Create a new user. A verification link is emailed; booking needs it.
    """
    created = UserService.create_user(db, user)
    background.add_task(send_verification, created.id)
    return created


def send_verification(user_id: uuid.UUID) -> None:
    from src.auth.email_verification import EmailVerificationService
    from src.core.db import SessionLocal
    with SessionLocal() as db:
        EmailVerificationService.send(db, user_id)


@router.get("/")
def get_users(db: DbSession, _: SuperUser, page: Paging) -> list[UserResponseSchema]:
    """
    List users, oldest first, paged. Admin only.
    """
    return UserService.get_users(db, page.limit, page.offset)


@router.get("/profile")
def get_current_user_profile(
    db: DbSession, current_user: CurrentUser
) -> UserResponseSchema:
    return current_user


@router.patch("/profile/edit", response_model=UserResponseSchema)
def update_user(db: DbSession, current_user: CurrentUser, user: UpdateUserSchema):
    """
    Update user profile.
    """
    return UserService.update_user(db, current_user.id, user)


@router.post("/profile/password", status_code=status.HTTP_204_NO_CONTENT,
             dependencies=[Depends(rate_limit.per_ip(rate_limit.LOGIN))])
def change_password(
    db: DbSession, current_user: CurrentUser, payload: ChangePasswordSchema
) -> None:
    """Changes the password and logs out every session, this one included."""
    UserService.change_password(
        db, current_user.id, payload.current_password, payload.new_password)


@router.get("/profile/export")
def export_my_data(db: DbSession, current_user: CurrentUser) -> JSONResponse:
    """Everything stored about you, as a JSON download."""
    rate_limit.hit(EXPORTS, str(current_user.id))
    from src.account.privacy import PrivacyService
    return JSONResponse(PrivacyService.export(db, current_user.id), headers={
        "Content-Disposition": 'attachment; filename="ticketflow-my-data.json"'})


@router.post("/profile/delete", status_code=status.HTTP_204_NO_CONTENT,
             dependencies=[Depends(rate_limit.per_ip(rate_limit.LOGIN))])
def delete_my_account(db: DbSession, current_user: CurrentUser, payload: DeleteAccountSchema) -> None:
    """Permanently deletes your personal data and signs you out everywhere.
    Payment records are kept, anonymized, as the law requires."""
    from src.account.privacy import PrivacyService
    PrivacyService.delete_account(db, current_user.id, payload.password)


@router.get("/{user_id}", response_model=UserResponseSchema)
def get_user(
    db: DbSession, user_id: uuid.UUID, current_user: CurrentUser
) -> UserResponseSchema:
    """
    Get user by ID. Users see only themselves; admins see anyone.
    """
    if user_id != current_user.id and not current_user.is_superuser:
        raise NotFoundException("user with a given id not found.")
    return UserService.get_user(db, user_id)
