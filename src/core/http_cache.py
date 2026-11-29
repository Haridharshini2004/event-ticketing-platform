"""Conditional GETs for public reads.

The ETag is a hash of the exact response body, so it's always correct (even
when the body has per-request parts like presigned image URLs). A client or
CDN that already has the current version sends If-None-Match and gets a
bodiless 304. A short max-age lets a CDN absorb a flash-sale crowd
refreshing the event page; stale-while-revalidate serves the cached copy
while it fetches a new one. Bookings never trust these numbers: stock is
checked under a lock.
"""
import hashlib
from typing import Any

from fastapi import Request, Response
from pydantic import TypeAdapter

from src.core.metrics import HTTP_CACHE


def conditional_json(request: Request, data: Any, schema: Any, max_age: int) -> Response:
    body = TypeAdapter(schema).dump_json(data)
    etag = f'W/"{hashlib.sha256(body).hexdigest()[:32]}"'
    headers = {"ETag": etag,
               "Cache-Control": f"public, max-age={max_age}, stale-while-revalidate={max_age * 6}"}
    if etag in {t.strip() for t in request.headers.get("if-none-match", "").split(",")}:
        HTTP_CACHE.labels(result="not_modified").inc()
        return Response(status_code=304, headers=headers)
    HTTP_CACHE.labels(result="full").inc()
    return Response(body, media_type="application/json", headers=headers)
