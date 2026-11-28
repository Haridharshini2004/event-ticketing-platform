from typing import List
import uuid
from fastapi import APIRouter

from src.account.dependencies import SuperUser
from src.account.schemas import (
    BaseRoleSchema,
    RoleResponseSchema,
    UpdateRoleSchema,
)
from src.account.services import RoleService
from src.core.db import DbSession


router = APIRouter(prefix="/roles", tags=["Account"])


# Reads stay public: the sign-up form needs the role list.
@router.get("/")
def get_roles(db: DbSession) -> List[RoleResponseSchema]:
    return RoleService.get_roles(db)


@router.post("/")
def create_roles(
    db: DbSession,
    role: BaseRoleSchema,
    _: SuperUser,
) -> RoleResponseSchema:
    return RoleService.create_role(db, role)


@router.get("/{role_id}")
def get_role(db: DbSession, role_id: uuid.UUID) -> RoleResponseSchema:
    return RoleService.get_role(db, role_id)


@router.patch("/{role_id}")
def update_role(
    db: DbSession, role_id: uuid.UUID, role: UpdateRoleSchema, _: SuperUser,
) -> RoleResponseSchema:
    return RoleService.update_role(db, role_id, role)
