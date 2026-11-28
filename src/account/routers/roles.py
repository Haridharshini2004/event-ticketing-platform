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
from src.audit import service as audit


router = APIRouter(prefix="/roles", tags=["Account"])


# Reads stay public: the sign-up form needs the role list.
@router.get("/")
def get_roles(db: DbSession) -> List[RoleResponseSchema]:
    return RoleService.get_roles(db)


@router.post("/")
def create_roles(
    db: DbSession,
    role: BaseRoleSchema,
    admin: SuperUser,
) -> RoleResponseSchema:
    created = RoleService.create_role(db, role)
    audit.record(db, "admin.role_created", actor_id=admin.id, target_type="role",
                 target_id=created.id, details=role.model_dump(), commit=True)
    return created


@router.get("/{role_id}")
def get_role(db: DbSession, role_id: uuid.UUID) -> RoleResponseSchema:
    return RoleService.get_role(db, role_id)


@router.patch("/{role_id}")
def update_role(
    db: DbSession, role_id: uuid.UUID, role: UpdateRoleSchema, admin: SuperUser,
) -> RoleResponseSchema:
    updated = RoleService.update_role(db, role_id, role)
    audit.record(db, "admin.role_updated", actor_id=admin.id, target_type="role",
                 target_id=role_id, details=role.model_dump(exclude_unset=True), commit=True)
    return updated
