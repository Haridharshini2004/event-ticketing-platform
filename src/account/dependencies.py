from typing import Annotated

from fastapi import Depends

from src.account.schemas import UserResponseSchema
from src.account.services import UserService
from src.core.exceptions import ForbiddenException

CurrentUser = Annotated[UserResponseSchema,
                         Depends(UserService.get_current_user)]


def _require_superuser(current_user: CurrentUser) -> UserResponseSchema:
    if not current_user.is_superuser:
        raise ForbiddenException("Admin access required.")
    return current_user


SuperUser = Annotated[UserResponseSchema, Depends(_require_superuser)]
