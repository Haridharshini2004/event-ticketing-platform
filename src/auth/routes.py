from datetime import timedelta
from typing import Annotated
from fastapi import Depends
from fastapi.routing import APIRouter
from fastapi.security import OAuth2PasswordRequestForm
from src.account.dependencies import CurrentUser
from src.account.services import UserService
from src.auth.schemas import TokenSchema
from src.auth.services import AuthService
from src.core import rate_limit
from src.core.db import DbSession
from src.core.exceptions import AuthenticationErrorException
from src.core.config import settings


router = APIRouter(prefix="/auth")


ACCESS_TOKEN_EXPIRE_MINUTES: int = settings.ACCESS_TOKEN_EXPIRE_MINUTES


@router.post("/token", dependencies=[Depends(rate_limit.per_ip(rate_limit.LOGIN))])
def login_for_access_token(
    db: DbSession,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
) -> TokenSchema:
    rate_limit.check_login_allowed(form_data.username)
    user = AuthService.authenticate_user(
        db, form_data.username, form_data.password)

    if not user:
        rate_limit.record_login_failure(form_data.username)
        # Same message either way, so login can't reveal which emails exist.
        raise AuthenticationErrorException("Incorrect email or password.")
    rate_limit.clear_login_failures(form_data.username)
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token: str = AuthService.create_access_token(
        user_id=user.id, expires_delta=access_token_expires,
        token_version=user.token_version,
    )

    obj: dict[str, str] = {
        "access_token": access_token,
        "token_type": "bearer"
    }

    return TokenSchema.model_validate(obj)


@router.post("/logout-all", status_code=204)
def logout_everywhere(db: DbSession, current_user: CurrentUser) -> None:
    """Revokes every token issued to this user, on every device."""
    UserService.bump_token_version(db, current_user.id)
