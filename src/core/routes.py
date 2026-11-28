from fastapi.routing import APIRouter
from sqlalchemy import select

from src.account.dependencies import CurrentUser, SuperUser
from src.core.db import DbSession
from src.core.models import DataLookup
from src.core.schemas import DataLookupResponseSchema, DataLookupSchema
from src.audit import service as audit


router = APIRouter()


@router.post("/data_lookups")
def create_data_lookups(
    db: DbSession, payload: DataLookupSchema, admin: SuperUser
) -> DataLookupResponseSchema:
    serialized_data = payload.model_dump(exclude_unset=True)

    instance = DataLookup(**serialized_data)

    db.add(instance)
    audit.record(db, "admin.lookup_created", actor_id=admin.id,
                 details={"type": payload.type, "value": payload.value})

    db.commit()

    db.refresh(instance)

    return DataLookupResponseSchema.model_validate(instance)


@router.get("/data_lookups")
def get_data_lookups(db: DbSession, _: CurrentUser) -> list[DataLookupResponseSchema]:
    result = db.scalars(
        select(DataLookup)
    ).all()

    return [DataLookupResponseSchema.model_validate(res) for res in result]
