from collections.abc import Callable

import sentry_sdk
from fastapi import Request, status
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError

from src.core.logger import logger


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
