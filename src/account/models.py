import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.models import AbstractBaseModel


class Role(AbstractBaseModel):
    __tablename__ = "roles"

    name: Mapped[str] = mapped_column(String(50), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)

    # Only these roles can be picked at sign-up; the rest are granted by an
    # admin.
    self_assignable: Mapped[bool] = mapped_column(
        Boolean(), nullable=False, default=False, server_default="false")

    def __repr__(self) -> str:
        return f"{self.name}"


class User(AbstractBaseModel):
    """
    User model for the application.
    This model represents a user in the system.
    """

    __tablename__ = "users"

    __table_args__ = (
        UniqueConstraint("role_id", "id"),
    )
    # TODO: Remove username
    username: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)

    email: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)

    role_id: Mapped[uuid.UUID] = mapped_column(Uuid(),  ForeignKey("roles.id"))

    password: Mapped[str] = mapped_column(String(100), nullable=False)

    is_active: Mapped[bool] = mapped_column(Boolean(), default=True)

    is_superuser: Mapped[bool] = mapped_column(Boolean(), default=False)

    is_profile_complete: Mapped[bool] = mapped_column(Boolean(), default=False)

    # Booking and creating events need a verified email (see
    # src/auth/email_verification.py).
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)

    # Two-factor sign-in (src/auth/mfa.py). The secret is encrypted; it's set
    # during setup and only active once totp_enabled_at is set. The last
    # accepted time step stops a code being replayed.
    totp_secret_enc: Mapped[str | None] = mapped_column(String(300), nullable=True)
    totp_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    totp_last_step: Mapped[int | None] = mapped_column(Integer(), nullable=True)

    # Embedded in every JWT; bumping it revokes all of the user's tokens
    # (log out everywhere, password change). JWTs are otherwise unrevocable.
    token_version: Mapped[int] = mapped_column(
        Integer(), nullable=False, default=0, server_default="0")

    # Relationships
    role: Mapped["Role"] = relationship(single_parent=True)

    profile: Mapped["UserProfile"] = relationship(back_populates="user")

    @property
    def mfa_enabled(self) -> bool:
        return self.totp_enabled_at is not None

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None

    def __repr__(self) -> str:
        return f"{self.username} <{self.email}>"


class UserProfile(AbstractBaseModel):
    """
    User profile model for the application.
    This model represents a user's profile in the system.
    """

    __tablename__ = "user_profiles"

    # Forcing one-to-one in db level
    __table_args__ = (UniqueConstraint("user_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("users.id"))

    first_name: Mapped[str] = mapped_column(String(50), nullable=False)

    last_name: Mapped[str] = mapped_column(String(50), nullable=False)

    # Relationships
    user: Mapped["User"] = relationship(back_populates="profile", single_parent=True)

    def __repr__(self) -> str:
        return f"{self.first_name} {self.last_name}"
