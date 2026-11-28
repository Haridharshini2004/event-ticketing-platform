from typing import Literal

from pydantic import BaseModel


class QueueStatusSchema(BaseModel):
    status: Literal["waiting", "admitted", "not_queued"]
    position: int | None
    expires_in: int | None
