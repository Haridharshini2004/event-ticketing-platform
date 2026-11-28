from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Query


@dataclass(frozen=True)
class Page:
    limit: int
    offset: int


def _page(limit: int = Query(50, ge=1, le=200),
          offset: int = Query(0, ge=0, le=100_000)) -> Page:
    return Page(limit, offset)


# Every list endpoint takes ?limit=&offset= (max 200 per page), so no request
# can make the server load and serialize an entire table.
Paging = Annotated[Page, Depends(_page)]
