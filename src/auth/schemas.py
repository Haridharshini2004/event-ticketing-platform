import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from src.account.schemas import UserResponseSchema


class TokenSchema(BaseModel):
    access_token: str
    token_type: str


class WebTokenSchema(TokenSchema):
    expires_in: int = Field(description="Access token lifetime in seconds.")
    user: UserResponseSchema


class LoginSchema(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class SessionSchema(BaseModel):
    id: uuid.UUID
    user_agent: str | None
    ip_address: str | None
    signed_in_at: datetime
    last_active_at: datetime
    current: bool


class PasswordResetRequestSchema(BaseModel):
    email: EmailStr


class PasswordResetConfirmSchema(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(max_length=200)


class TokenOnlySchema(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class MfaChallengeSchema(BaseModel):
    """Returned by /auth/login instead of a session when 2FA is on."""
    mfa_required: bool = True
    mfa_token: str


class MfaCompleteSchema(BaseModel):
    mfa_token: str = Field(max_length=1000)
    code: str = Field(min_length=6, max_length=20)


class MfaCodeSchema(BaseModel):
    code: str = Field(min_length=6, max_length=20)


class MfaSetupSchema(BaseModel):
    secret: str
    otpauth_uri: str
    qr_png_base64: str
