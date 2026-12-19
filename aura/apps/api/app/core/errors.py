"""Error types and safe HTTP error responses.

Phase 0 SEC-11 found five Cook_GPT handlers returning `str(e)` straight to the
client, leaking Pinecone host names, index names and SDK internals to an
unauthenticated caller.

The contract here:

* Clients receive a stable machine-readable `code`, a human message written for
  them, and a `correlation_id`.
* The exception detail, traceback and any upstream text stay server-side,
  reachable only by looking up the correlation ID in the logs.
* Unhandled exceptions produce exactly one generic 500 body. There is no code
  path that formats an arbitrary exception into a response.

Tenant-safety note: `NotFoundError` is deliberately used for *both* "does not
exist" and "exists but belongs to another tenant". Distinguishing them would
leak resource existence across tenants, which Step 5 forbids.
"""

from __future__ import annotations

import enum
import uuid
from typing import Any

from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger

logger = get_logger(__name__)


class ErrorCode(str, enum.Enum):
    """Stable error identifiers. Clients may branch on these; messages may change."""

    # --- Authentication / authorisation ---
    AUTH_REQUIRED = "auth_required"
    AUTH_INVALID_TOKEN = "auth_invalid_token"  # noqa: S105 - error code, not a secret
    AUTH_EXPIRED_TOKEN = "auth_expired_token"  # noqa: S105 - error code, not a secret
    AUTH_UNTRUSTED_ISSUER = "auth_untrusted_issuer"
    AUTH_INVALID_AUDIENCE = "auth_invalid_audience"
    AUTH_NOT_CONFIGURED = "auth_not_configured"
    FORBIDDEN = "forbidden"

    # --- Resources ---
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"

    # --- Validation ---
    VALIDATION_ERROR = "validation_error"
    RATE_LIMITED = "rate_limited"
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    INVALID_HOST = "invalid_host"

    # --- Providers ---
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_NOT_APPROVED = "provider_not_approved"

    # --- Server ---
    INTERNAL_ERROR = "internal_error"
    SERVICE_UNAVAILABLE = "service_unavailable"


class AuraError(Exception):
    """Base class for errors that are safe to surface to a client.

    `message` is written for the caller. Anything that would help an attacker
    understand the internals belongs in `log_context`, which is logged and never
    serialised into the response.
    """

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    code: ErrorCode = ErrorCode.INTERNAL_ERROR

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: ErrorCode | None = None,
        log_context: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if code is not None:
            self.code = code
        self.log_context = log_context or {}
        self.headers = headers or {}


class AuthenticationError(AuraError):
    status_code = status.HTTP_401_UNAUTHORIZED
    code = ErrorCode.AUTH_INVALID_TOKEN

    def __init__(self, message: str = "Authentication failed.", **kwargs: Any) -> None:
        # RFC 6750: a 401 from a bearer-token resource must carry this header.
        headers = kwargs.pop("headers", None) or {"WWW-Authenticate": "Bearer"}
        super().__init__(message, headers=headers, **kwargs)


class AuthNotConfiguredError(AuraError):
    """Clerk is not configured, so identity cannot be verified.

    This is 503, not 401: the caller did nothing wrong, the server is unable to
    authenticate anyone. It is the fail-closed path required by Step 3 and the
    direct inversion of Phase 0 SEC-01.
    """

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = ErrorCode.AUTH_NOT_CONFIGURED

    def __init__(
        self,
        message: str = (
            "Authentication is not configured on this server. "
            "Protected resources are unavailable."
        ),
        **kwargs: Any,
    ) -> None:
        super().__init__(message, **kwargs)


class ForbiddenError(AuraError):
    status_code = status.HTTP_403_FORBIDDEN
    code = ErrorCode.FORBIDDEN

    def __init__(self, message: str = "Not permitted.", **kwargs: Any) -> None:
        super().__init__(message, **kwargs)


class NotFoundError(AuraError):
    """Resource absent, or present but owned by another tenant.

    These two cases are intentionally indistinguishable from outside. See the
    module docstring.
    """

    status_code = status.HTTP_404_NOT_FOUND
    code = ErrorCode.NOT_FOUND

    def __init__(self, message: str = "Resource not found.", **kwargs: Any) -> None:
        super().__init__(message, **kwargs)


class ConflictError(AuraError):
    status_code = status.HTTP_409_CONFLICT
    code = ErrorCode.CONFLICT


class ValidationError(AuraError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    code = ErrorCode.VALIDATION_ERROR


class UnsupportedMediaTypeError(AuraError):
    status_code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    code = ErrorCode.UNSUPPORTED_MEDIA_TYPE


class PayloadTooLargeError(AuraError):
    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    code = ErrorCode.PAYLOAD_TOO_LARGE


class RateLimitedError(AuraError):
    """Too many requests from one caller.

    Carries `Retry-After` because a client that does not know when to come
    back will either give up or spin. The widget reads it and shows a wait
    rather than an error.

    The message deliberately does not say which limit was hit or how much
    allowance remains. Both would let someone map the limiter cheaply, and
    neither helps a legitimate caller, who only needs to know how long to
    wait.
    """

    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = ErrorCode.RATE_LIMITED

    def __init__(
        self,
        message: str = "Too many requests. Please wait a moment and try again.",
        *,
        retry_after: int = 1,
        limit: int | None = None,
    ) -> None:
        super().__init__(
            message,
            headers={"Retry-After": str(max(1, retry_after))},
            log_context={"limit": limit} if limit is not None else {},
        )
        self.retry_after = max(1, retry_after)


class ProviderUnavailableError(AuraError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = ErrorCode.PROVIDER_UNAVAILABLE


class ProviderNotApprovedError(AuraError):
    """A provider exists but has not cleared data-processing review.

    Raised rather than silently falling back to a permitted provider: Phase 0
    SEC-07 was exactly a silent fallback to an unapproved third party.
    """

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = ErrorCode.PROVIDER_NOT_APPROVED


def new_correlation_id() -> str:
    return uuid.uuid4().hex


def error_body(code: ErrorCode, message: str, correlation_id: str, **extra: Any) -> dict[str, Any]:
    """Build the single error envelope used by every error response."""
    body: dict[str, Any] = {
        "error": {
            "code": code.value,
            "message": message,
            "correlation_id": correlation_id,
        }
    }
    if extra:
        body["error"]["details"] = extra
    return body


async def aura_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle a known AuraError: client sees the message, logs get the context."""
    assert isinstance(exc, AuraError)
    correlation_id = getattr(request.state, "correlation_id", None) or new_correlation_id()

    logger.warning(
        "request_failed",
        correlation_id=correlation_id,
        error_code=exc.code.value,
        status_code=exc.status_code,
        path=request.url.path,
        method=request.method,
        **exc.log_context,
    )

    return JSONResponse(
        status_code=exc.status_code,
        content=error_body(exc.code, exc.message, correlation_id),
        headers=exc.headers,
    )


async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Map FastAPI/Starlette HTTPExceptions into the same envelope.

    Must accept the *Starlette* base class, not `fastapi.HTTPException`.
    Starlette raises its own type for routing-level errors (404 unmatched route,
    405 method not allowed), and `fastapi.HTTPException` is a subclass — so
    checking against the FastAPI type turns every 405 into an unhandled 500.
    """
    if not isinstance(exc, StarletteHTTPException):
        return await unhandled_exception_handler(request, exc)
    correlation_id = getattr(request.state, "correlation_id", None) or new_correlation_id()

    code = {
        status.HTTP_401_UNAUTHORIZED: ErrorCode.AUTH_REQUIRED,
        status.HTTP_403_FORBIDDEN: ErrorCode.FORBIDDEN,
        status.HTTP_404_NOT_FOUND: ErrorCode.NOT_FOUND,
        status.HTTP_409_CONFLICT: ErrorCode.CONFLICT,
        status.HTTP_413_REQUEST_ENTITY_TOO_LARGE: ErrorCode.PAYLOAD_TOO_LARGE,
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: ErrorCode.UNSUPPORTED_MEDIA_TYPE,
        status.HTTP_422_UNPROCESSABLE_ENTITY: ErrorCode.VALIDATION_ERROR,
        status.HTTP_429_TOO_MANY_REQUESTS: ErrorCode.RATE_LIMITED,
        status.HTTP_503_SERVICE_UNAVAILABLE: ErrorCode.SERVICE_UNAVAILABLE,
    }.get(exc.status_code, ErrorCode.INTERNAL_ERROR)

    message = exc.detail if isinstance(exc.detail, str) else "Request failed."

    logger.info(
        "http_exception",
        correlation_id=correlation_id,
        status_code=exc.status_code,
        path=request.url.path,
        method=request.method,
    )
    return JSONResponse(
        status_code=exc.status_code,
        content=error_body(code, message, correlation_id),
        headers=getattr(exc, "headers", None) or {},
    )


async def validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Report *where* a request was malformed without echoing submitted values.

    Pydantic's default error payload includes the offending input. For an upload
    or a chat body that is user content, so only the field location and the rule
    that failed are returned.
    """
    correlation_id = getattr(request.state, "correlation_id", None) or new_correlation_id()

    fields: list[dict[str, str]] = []
    raw_errors = getattr(exc, "errors", None)
    if callable(raw_errors):
        for err in raw_errors():
            location = ".".join(str(part) for part in err.get("loc", ()) if part != "body")
            fields.append({"field": location or "body", "reason": str(err.get("type", "invalid"))})

    logger.info(
        "request_validation_failed",
        correlation_id=correlation_id,
        path=request.url.path,
        method=request.method,
        field_count=len(fields),
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content=error_body(
            ErrorCode.VALIDATION_ERROR,
            "Request validation failed.",
            correlation_id,
            fields=fields,
        ),
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Last resort. The client learns nothing beyond a correlation ID."""
    correlation_id = getattr(request.state, "correlation_id", None) or new_correlation_id()

    logger.error(
        "unhandled_exception",
        correlation_id=correlation_id,
        path=request.url.path,
        method=request.method,
        exception_type=type(exc).__name__,
        exc_info=True,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=error_body(
            ErrorCode.INTERNAL_ERROR,
            "An internal error occurred. Quote the correlation ID when reporting this.",
            correlation_id,
        ),
    )
