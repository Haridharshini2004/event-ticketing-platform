from collections.abc import Callable

import sentry_sdk
from fastapi import Request, status
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from src.core.logger import logger
from src.core.metrics import OVERLOAD


class AuthenticationErrorException(Exception):
    def __init__(self, message: str = "Could not validate user"):
        self.message = message
        super().__init__(self.message)


class NotFoundException(Exception):
    def __init__(self, message: str = "Resource Not Found.") -> None:
        self.message: str = message
        super().__init__(self.message)


class NoEnoughTicketException(Exception):
    def __init__(self, message: str = "No enough tickets available.") -> None:
        self.message: str = message
        super().__init__(self.message)


class BadRequestException(Exception):
    def __init__(self, message: str = "Bad request.") -> None:
        self.message: str = message
        super().__init__(self.message)


class ForbiddenException(Exception):
    def __init__(self, message: str = "Not allowed.") -> None:
        self.message: str = message
        super().__init__(self.message)


class IdempotencyConflictException(Exception):
    def __init__(self, message: str = "Idempotency-Key conflict.") -> None:
        self.message: str = message
        super().__init__(self.message)


class RateLimitedException(Exception):
    def __init__(self, retry_after: int,
                 message: str = "Too many requests. Slow down and retry shortly.") -> None:
        self.retry_after = retry_after
        self.message = message
        super().__init__(message)


class ServiceUnavailableException(Exception):
    def __init__(self, message: str = "Temporarily unavailable. Please retry shortly.") -> None:
        self.message = message
        super().__init__(message)


class InternalInvariantError(Exception):
    """Raised when the backend hits an unexpected
    state that shouldn't happen in production."""

    def __init__(self, message: str = "An internal error occurred.") -> None:
        self.message: str = message
        super().__init__(self.message)


# * I didn't want to put the registratio code in the main.py
# * file so I just used this function to accept app.
def register_global_exceptions(app: Callable) -> None:
    """
    A wrapper function to register Global exceptions.
    """

    @app.exception_handler(AuthenticationErrorException)
    def authentication_error_exception_handler(
        request: Request, exc: AuthenticationErrorException
    ) -> JSONResponse:
        logger.info(f"{exc.message}")
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": exc.message}
        )

    @app.exception_handler(NotFoundException)
    def not_found_exception_handler(
        request: Request, exc: NotFoundException
    ) -> JSONResponse:
        logger.exception(f"{exc.message}")
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": exc.message}
        )

    @app.exception_handler(NoEnoughTicketException)
    def no_enough_ticket_available_exception_handler(
        request: Request, exc: NoEnoughTicketException
    ) -> JSONResponse:
        logger.info(f"{exc.message}")
        return JSONResponse(status_code=409, content={"detail": exc.message})

    @app.exception_handler(IdempotencyConflictException)
    def idempotency_conflict_exception_handler(
        request: Request, exc: IdempotencyConflictException
    ) -> JSONResponse:
        logger.info(f"{exc.message}")
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": exc.message}
        )

    @app.exception_handler(BadRequestException)
    @app.exception_handler(ForbiddenException)
    def client_error_exception_handler(request: Request, exc) -> JSONResponse:
        logger.info(f"{exc.message}")
        code = 403 if isinstance(exc, ForbiddenException) else 400
        return JSONResponse(status_code=code, content={"detail": exc.message})

    @app.exception_handler(RateLimitedException)
    def rate_limited_handler(request: Request, exc: RateLimitedException) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": exc.message},
            headers={"Retry-After": str(exc.retry_after)},
        )

    @app.exception_handler(OperationalError)
    @app.exception_handler(SQLAlchemyTimeoutError)
    def database_overload_handler(request: Request, exc: Exception) -> JSONResponse:
        """Pool exhausted, or Postgres cancelled a statement for exceeding
        lock_timeout / statement_timeout: the database is saturated, which is
        a retryable 503. Anything else is a real error."""
        if isinstance(exc, SQLAlchemyTimeoutError):
            reason = "db_pool"
        else:
            code = getattr(getattr(exc, "orig", None), "pgcode", None)
            reason = {"55P03": "db_lock_timeout", "57014": "db_statement_timeout"}.get(code)
            if reason is None and (code is None or getattr(exc, "connection_invalidated", False)):
                reason = "db_unavailable"  # can't reach Postgres: also retryable
            if reason is None:
                logger.exception("Database error")
                return JSONResponse(status_code=500, content={"detail": "Internal server error."})
        OVERLOAD.labels(reason=reason).inc()
        logger.warning(f"Overloaded ({reason}): {request.method} {request.url.path}")
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            content={"detail": "We're very busy right now. Please retry in a moment."},
                            headers={"Retry-After": "2"})

    @app.exception_handler(IntegrityError)
    def integrity_error_handler(request: Request, exc: IntegrityError) -> JSONResponse:
        """Two requests can both pass a "does it exist?" check; the unique
        constraint then stops the second. That's a conflict, not a crash.
        Any other constraint failure is a bug."""
        if getattr(exc.orig, "pgcode", None) == "23505":  # unique_violation
            logger.info(f"Duplicate write: {request.method} {request.url.path}")
            return JSONResponse(status_code=status.HTTP_409_CONFLICT,
                                content={"detail": "That already exists."})
        sentry_sdk.capture_exception(exc)
        logger.error("Integrity error", exc_info=exc)
        return JSONResponse(status_code=500, content={"detail": "Internal server error."})

    @app.exception_handler(ServiceUnavailableException)
    @app.exception_handler(RedisError)
    def unavailable_handler(request: Request, exc: Exception) -> JSONResponse:
        # A Redis outage on a path that can't safely degrade (idempotency,
        # waiting queue) is a retryable 503, not a 500.
        logger.error(f"Service unavailable: {exc!r}")
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": ServiceUnavailableException().message},
            headers={"Retry-After": "5"},
        )

    @app.exception_handler(InternalInvariantError)
    def internal_invariant_exception_handler(
        request: Request, exc: InternalInvariantError
    ) -> JSONResponse:
        # Our own "can't happen" errors: report them (handled exceptions
        # don't reach Sentry on their own). No-op without SENTRY_DSN.
        sentry_sdk.capture_exception(exc)
        logger.error(f"{exc.message}")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error."},
        )
