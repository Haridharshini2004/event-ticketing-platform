"""Authentication endpoints.

Two ways in:
- POST /auth/token: OAuth2 password form, returns a bearer token only. For
  API clients and the Swagger "Authorize" button.
- POST /auth/login: for the web app. Returns a short-lived access token (kept
  in memory) and sets a rotating refresh token in an httpOnly cookie, which
  POST /auth/refresh exchanges for a new pair.
"""
import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import BackgroundTasks, Cookie, Depends, Header, Request, Response, status
from fastapi.routing import APIRouter
from fastapi.security import OAuth2PasswordRequestForm

from src.account.dependencies import CurrentUser
from src.account.schemas import UserResponseSchema
from src.account.services import UserService
from src.audit import service as audit
from src.auth.email_verification import EmailVerificationService
from src.auth.password_reset import PasswordResetService, send_reset_email
from src.auth.schemas import (
    LoginSchema,
    PasswordResetConfirmSchema,
    PasswordResetRequestSchema,
    SessionSchema,
    TokenOnlySchema,
    TokenSchema,
    WebTokenSchema,
)
from src.auth.services import AuthService
from src.auth.sessions import COOKIE_NAME, SessionService, clear_cookie, set_cookie
from src.core import rate_limit
from src.core.config import settings
from src.core.db import DbSession
from src.core.exceptions import AuthenticationErrorException, ForbiddenException, RateLimitedException
from src.core.metrics import AUTH_EVENTS

router = APIRouter(prefix="/auth", tags=["Auth"])

ACCESS_TOKEN_EXPIRE_MINUTES: int = settings.ACCESS_TOKEN_EXPIRE_MINUTES
RefreshCookie = Annotated[str | None, Cookie(alias=COOKIE_NAME)]

REFRESH = rate_limit.Limit("refresh", limit=60, window_seconds=60)
RESET_PER_IP = rate_limit.Limit("reset", limit=5, window_seconds=60 * 60)
RESET_PER_EMAIL = rate_limit.Limit("reset_email", limit=3, window_seconds=60 * 60)


def require_fetch_header(x_requested_with: Annotated[str | None, Header()] = None) -> None:
    """CSRF defence in depth for cookie-authenticated endpoints. SameSite=Strict
    already stops cross-site requests from carrying the cookie; a plain HTML
    form also can't set custom headers, and a cross-origin script would need a
    CORS preflight, which this API never grants."""
    if x_requested_with != "fetch":
        raise ForbiddenException("Missing X-Requested-With header.")


def _check_credentials(db: DbSession, email: str, password: str) -> UserResponseSchema:
    rate_limit.check_login_allowed(email)
    user = AuthService.authenticate_user(db, email, password)
    if not user:
        rate_limit.record_login_failure(email)
        AUTH_EVENTS.labels(event="login_failed").inc()
        audit.record(db, "auth.login_failed", details={"email": email.lower()[:100]}, commit=True)
        # Same message either way, so login can't reveal which emails exist.
        raise AuthenticationErrorException("Incorrect email or password.")
    rate_limit.clear_login_failures(email)
    AUTH_EVENTS.labels(event="login").inc()
    audit.record(db, "auth.login", actor_id=user.id, commit=True)
    return user


def _access_token(user) -> str:
    return AuthService.create_access_token(
        user_id=user.id, expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
        token_version=user.token_version)


def _web_token(user) -> WebTokenSchema:
    return WebTokenSchema(
        access_token=_access_token(user), token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponseSchema.model_validate(user))


@router.post("/token", dependencies=[Depends(rate_limit.per_ip(rate_limit.LOGIN))])
def login_for_access_token(
    db: DbSession,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
) -> TokenSchema:
    """API clients and Swagger: bearer token only, no cookie."""
    user = _check_credentials(db, form_data.username, form_data.password)
    return TokenSchema(access_token=_access_token(user), token_type="bearer")


@router.post("/login", dependencies=[Depends(rate_limit.per_ip(rate_limit.LOGIN))])
def login(
    db: DbSession, payload: LoginSchema, request: Request, response: Response
) -> WebTokenSchema:
    """Web app sign-in: access token in the body, refresh token in a cookie."""
    user = _check_credentials(db, payload.email, payload.password)
    raw = SessionService.start(db, user.id, request)
    db.commit()
    set_cookie(response, raw)
    return _web_token(user)


@router.post("/refresh", dependencies=[Depends(require_fetch_header)])
def refresh(
    db: DbSession, request: Request, response: Response, refresh_cookie: RefreshCookie = None,
) -> WebTokenSchema:
    """Rotates the refresh cookie and returns a fresh access token."""
    rate_limit.hit(REFRESH, rate_limit.client_ip(request))
    user, raw = SessionService.rotate(db, refresh_cookie, request)
    set_cookie(response, raw)
    return _web_token(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT,
             dependencies=[Depends(require_fetch_header)])
def logout(db: DbSession, response: Response, refresh_cookie: RefreshCookie = None) -> None:
    """Signs out this device. The short-lived access token simply expires."""
    user_id = SessionService.end(db, refresh_cookie)
    if user_id:
        audit.record(db, "auth.logout", actor_id=user_id, commit=True)
    clear_cookie(response)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
def logout_everywhere(db: DbSession, current_user: CurrentUser, response: Response) -> None:
    """Revokes every token issued to this user, on every device."""
    UserService.bump_token_version(db, current_user.id)
    SessionService.end_all(db, current_user.id)
    audit.record(db, "auth.logout_all", actor_id=current_user.id, commit=True)
    clear_cookie(response)


@router.get("/sessions")
def list_sessions(
    db: DbSession, current_user: CurrentUser, refresh_cookie: RefreshCookie = None,
) -> list[SessionSchema]:
    """Devices where this account is signed in."""
    current = SessionService.family_of(db, refresh_cookie)
    return [SessionSchema(**s, current=s["id"] == current)
            for s in SessionService.list_active(db, current_user.id)]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_session(db: DbSession, session_id: uuid.UUID, current_user: CurrentUser) -> None:
    """Signs out one device. Its access token lapses within minutes."""
    SessionService.revoke(db, current_user.id, session_id)
    audit.record(db, "auth.session_revoked", actor_id=current_user.id,
                 target_type="session", target_id=session_id, commit=True)


@router.post("/verify-email", status_code=status.HTTP_204_NO_CONTENT,
             dependencies=[Depends(rate_limit.per_ip(RESET_PER_IP))])
def verify_email(db: DbSession, payload: TokenOnlySchema) -> None:
    EmailVerificationService.confirm(db, payload.token)


@router.post("/verify-email/resend", status_code=status.HTTP_202_ACCEPTED)
def resend_verification(db: DbSession, current_user: CurrentUser) -> dict[str, str]:
    rate_limit.hit(RESET_PER_EMAIL, current_user.email.lower())
    if current_user.email_verified:
        return {"detail": "Your email is already verified."}
    EmailVerificationService.send(db, current_user.id)
    return {"detail": f"We've sent a new link to {current_user.email}."}


@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(rate_limit.per_ip(RESET_PER_IP))])
def request_password_reset(
    db: DbSession, payload: PasswordResetRequestSchema, background: BackgroundTasks,
) -> dict[str, str]:
    """Always the same answer, so it can't reveal whether an email exists."""
    try:
        rate_limit.hit(RESET_PER_EMAIL, payload.email.lower())
        to_send = PasswordResetService.request(db, payload.email)
    except RateLimitedException:
        to_send = None  # stop email-bombing someone, silently
    if to_send:
        background.add_task(send_reset_email, *to_send)
    return {"detail": "If that email has an account, we've sent a reset link."}


@router.post("/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT,
             dependencies=[Depends(rate_limit.per_ip(RESET_PER_IP))])
def confirm_password_reset(db: DbSession, payload: PasswordResetConfirmSchema) -> None:
    PasswordResetService.confirm(db, payload.token, payload.new_password)
