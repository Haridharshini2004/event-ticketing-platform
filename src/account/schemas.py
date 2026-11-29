import uuid

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from src.core.schemas import BaseResponseSchema


class BaseRoleSchema(BaseModel):
    name: str = Field(max_length=10)
    code: str = Field(max_length=10)
    self_assignable: bool = False

    model_config: ConfigDict = {"from_attributes": True}


class UpdateRoleSchema(BaseModel):
    name: str | None = None
    code: str | None = None
    self_assignable: bool | None = None


class RoleResponseSchema(BaseRoleSchema, BaseResponseSchema):
    model_config: ConfigDict = {"from_attributes": True}


class UpdateUserSchema(BaseModel):
    username: str | None = None


class BaseUserSchema(BaseModel):
    # TODO: Remove username once it's removed from the model
    username: str
    email: EmailStr = Field(..., min_length=5, max_length=50)

    model_config: ConfigDict = {"from_attributes": True}


class UserSchema(BaseUserSchema):
    # Matches the users.username column; longer values used to 500.
    username: str = Field(min_length=3, max_length=10, pattern=r"^[A-Za-z0-9_]+$")
    role_id: uuid.UUID
    # Length and strength are checked by src/auth/password_policy.py, which
    # gives clearer messages than a schema constraint.
    password: str = Field(..., max_length=200)
    confirm_password: str = Field(..., max_length=200)

    model_config: ConfigDict = {"from_attributes": True}


class UserResponseSchema(BaseUserSchema, BaseResponseSchema):
    role: BaseRoleSchema
    is_active: bool
    is_superuser: bool
    email_verified: bool = False
    mfa_enabled: bool = False
    token_version: int = Field(default=0, exclude=True)
    is_profile_complete: bool

    model_config: ConfigDict = {"from_attributes": True}


class ChangePasswordSchema(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


class DeleteAccountSchema(BaseModel):
    password: str = Field(max_length=200)
