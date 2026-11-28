import uuid
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from passlib.context import CryptContext
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError

from src.account.models import Role, User
from src.account.repositories import RoleRepository, UserRepository
from src.account.schemas import (
    BaseRoleSchema,
    RoleResponseSchema,
    UserResponseSchema,
    UserSchema,
)
from src.audit import service as audit
from src.auth.password_policy import validate_password
from src.core.config import settings
from src.core.db import DbSession
from src.core.exceptions import (
    AuthenticationErrorException,
    BadRequestException,
    InternalInvariantError,
    NotFoundException,
)

bcrypt_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

SECRET_KEY: str = settings.SECRET_KEY
ALGORITHM: str = settings.ALGORITHM

if not SECRET_KEY or not ALGORITHM:
    raise InternalInvariantError(
        "Missing SECRET_KEY or ALGORITHM in .env file.")


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token")

oauth_token_bearer = Annotated[str, Depends(oauth2_scheme)]


class RoleService:
    @staticmethod
    def create_role(
        db: DbSession, validated_data: BaseRoleSchema
    ) -> RoleResponseSchema:
        serialized_data: dict[str, Any] = validated_data.model_dump(
            exclude_unset=True)
        try:
            role = RoleRepository.create_role(db, serialized_data)

            return RoleResponseSchema.model_validate(role)
        except SQLAlchemyError as e:
            raise InternalInvariantError(
                f"Database Error while creating role.{str(e)}") from e

    @staticmethod
    def get_roles(db: DbSession) -> list[RoleResponseSchema]:
        try:
            result = RoleRepository.get_roles(db)
            if not result:
                return []
            return [RoleResponseSchema.model_validate(role) for role in result]
        except SQLAlchemyError as e:
            raise InternalInvariantError(
                f"Database Error while fetching roles. {str(e)}") from e
        except Exception as e:
            raise InternalInvariantError(f"Error {str(e)}") from e

    @staticmethod
    def get_role(db: DbSession, role_id: uuid.UUID) -> RoleResponseSchema:
        try:
            role: Role | None = RoleRepository.get_role_by_id(db, role_id)
        except SQLAlchemyError as e:
            raise InternalInvariantError(f"Error: {str(e)}") from e
        if not role:
            raise NotFoundException("Role with the given id not found.")
        return RoleResponseSchema.model_validate(role)

    @staticmethod
    def update_role(
        db: DbSession, role_id: uuid.UUID, role: BaseRoleSchema
    ) -> RoleResponseSchema:
        serialized_data: dict[str, Any] = role.model_dump(
            exclude_unset=True)
        role_obj: Role | None = RoleRepository.get_role_by_id(db, role_id)
        if role_obj is None:
            raise NotFoundException("Role with the given id not found.")

        try:
            RoleRepository.update_role(db, role_obj, serialized_data)
            return RoleResponseSchema.model_validate(role_obj)
        except SQLAlchemyError as e:
            raise InternalInvariantError(f"Failed to update role. {str(e)}") from e


class UserService:
    @staticmethod
    def get_password_hash(password: str) -> str:
        return bcrypt_context.hash(password)

    @staticmethod
    def create_user(
        db: DbSession,
        validated_data: UserSchema
    ) -> UserResponseSchema:
        serialized_data: dict[str, Any] = validated_data.model_dump(
            exclude_unset=True, exclude={"confirm_password"}
        )
        password = serialized_data.pop("password")

        if password != validated_data.confirm_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Passwords do not match.",
            )
        validate_password(password, email=validated_data.email,
                          username=validated_data.username)

        if UserRepository.get_user_by_email(db, validated_data.email):
            raise BadRequestException("This email is already registered.")
        if UserRepository.get_user_by_username(db, validated_data.username):
            raise BadRequestException("This username is taken.")

        role: Role | None = RoleRepository.get_role_by_id(
            db, validated_data.role_id)
        if not role or not role.self_assignable:
            raise BadRequestException(
                "This role cannot be chosen at sign-up.")

        hashed_pass = UserService.get_password_hash(password)

        if not hashed_pass:
            raise InternalInvariantError("Password Hashing Failed.")

        serialized_data.update(password=hashed_pass)
        try:
            instance: User = UserRepository.create_user(db, serialized_data)
            audit.record(db, "account.created", actor_id=instance.id,
                         details={"role": role.code}, commit=True)
            return UserResponseSchema.model_validate(instance)
        except SQLAlchemyError as e:
            raise InternalInvariantError(
                f"Database Error while creating user. {str(e)}") from e

    @staticmethod
    def get_users(db: DbSession, limit: int = 50, offset: int = 0) -> list[UserResponseSchema]:
        try:
            users = UserRepository.get_users(db, limit, offset)
            return [UserResponseSchema.model_validate(user) for user in users]
        except SQLAlchemyError as e:
            raise InternalInvariantError(
                f"Database Error while fetching users. {str(e)}") from e

    @staticmethod
    def get_user(db: DbSession, user_id: uuid.UUID) -> UserResponseSchema:
        try:
            user: User | None = UserRepository.get_user_by_id(db, user_id)

            if not user:
                raise NotFoundException("user with a given id not found.")

            return UserResponseSchema.model_validate(user)
        except SQLAlchemyError as e:
            raise InternalInvariantError(
                f"Database Error while fetching user. {str(e)}") from e

    @staticmethod
    def update_user(
        db: DbSession, user_id: uuid.UUID, user: UserSchema
    ) -> UserResponseSchema:
        serialized_data: dict[str, Any] = user.model_dump(exclude_unset=True)
        try:
            user_obj: User | None = UserRepository.get_user_by_id(db, user_id)

            if not user_obj:
                raise NotFoundException("user with a given id not found.")

            updated_user = UserRepository.update_user(
                db, user_obj, serialized_data)

            return UserResponseSchema.model_validate(updated_user)
        except SQLAlchemyError as e:
            raise InternalInvariantError(
                f"Database Error while updating users. {str(e)}") from e

    @staticmethod
    def bump_token_version(db: DbSession, user_id: uuid.UUID) -> None:
        # Atomic in SQL, so two concurrent revocations can't collide.
        db.execute(update(User).where(User.id == user_id)
                   .values(token_version=User.token_version + 1))
        db.commit()

    @staticmethod
    def change_password(db: DbSession, user_id: uuid.UUID,
                        current_password: str, new_password: str) -> None:
        user = UserRepository.get_user_by_id(db, user_id)
        if not bcrypt_context.verify(current_password, user.password):
            raise BadRequestException("Current password is incorrect.")
        if current_password == new_password:
            raise BadRequestException("Choose a password you haven't been using.")
        validate_password(new_password, email=user.email, username=user.username)
        user.password = UserService.get_password_hash(new_password)
        audit.record(db, "auth.password_changed", actor_id=user_id)
        db.commit()
        # Any stolen token or session stops working along with the old password.
        UserService.bump_token_version(db, user_id)
        from src.auth.sessions import SessionService  # avoid an import cycle
        SessionService.end_all(db, user_id)

    @staticmethod
    def get_current_user(db: DbSession, token: oauth_token_bearer) -> UserResponseSchema:
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            user_id = payload.get("user_id")
            if not user_id:
                raise AuthenticationErrorException()
        except jwt.InvalidTokenError:
            raise AuthenticationErrorException() from None
        user: User | None = UserRepository.get_user_by_id(db, user_id)
        if (not user or not user.is_active
                or payload.get("ver", 0) != user.token_version):
            raise AuthenticationErrorException()

        current_user = UserResponseSchema.model_validate(user)
        # Hand the connection back before the endpoint waits for a worker
        # thread; holding it there deadlocks the pool under load.
        db.close()
        return current_user
