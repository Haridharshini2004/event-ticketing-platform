import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, model_validator


class BaseResponseSchema:
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class DataLookupSchema(BaseModel):
    type: str
    name: str
    value: str
    description: str
    remark: str


class DataLookupResponseSchema(DataLookupSchema, BaseResponseSchema):
    model_config: ConfigDict = {
        "from_attributes": True
    }


class PatchSchema(BaseModel):
    """For PATCH bodies: a field may be left out, but not set to null. Every
    patchable column is NOT NULL, so a null would only fail at the database."""

    @model_validator(mode="after")
    def _no_explicit_nulls(self):
        nulls = sorted(f for f in self.model_fields_set if getattr(self, f) is None)
        if nulls:
            raise ValueError(f"These fields can't be null: {', '.join(nulls)}")
        return self
