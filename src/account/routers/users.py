import uuid
from typing import List
from fastapi import APIRouter, status
from src.account.dependencies import CurrentUser, SuperUser

from src.account.schemas import (
    UpdateUserSchema,
    UserSchema,
    UserResponseSchema,
)

from src.account.services import UserService
from src.core.db import DbSession
from src.core.exceptions import NotFoundException

router = APIRouter(prefix="/users", tags=["Account"])


@router.post(
    "/",
    response_model=UserResponseSchema,
    status_code=status.HTTP_201_CREATED,
)
def create_user(db: DbSession, user: UserSchema) -> UserResponseSchema:
    """
    Create a new user.
    """
    return UserService.create_user(db, user)


@router.get("/")
def get_users(db: DbSession, _: SuperUser) -> List[UserResponseSchema]:
    """
    Get all users. Admin only.
    """
    return UserService.get_users(db)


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
