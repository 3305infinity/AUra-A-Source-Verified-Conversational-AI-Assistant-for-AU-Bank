"""FastAPI application factory.

Startup order matters and is deliberate:

1. Configure logging first, so every later step is logged under the redaction
   policy rather than through a default handler.
2. Initialise the database engine (lazy connect — no network at import).
3. Build the storage backend.
4. Build the token verifier and warm the JWKS, if auth is configured.

Nothing here reaches the network for a model download. Embedding providers load
lazily on first use (Step 7), so `uvicorn app.main:app` starts in milliseconds
and an unreachable model surfaces at the call site, not as a boot hang.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.auth import ClerkTokenVerifier
from app.core.config import Settings, get_settings
from app.core.errors import (
    AuraError,
    ErrorCode,
    aura_error_handler,
    error_body,
    http_exception_handler,
    new_correlation_id,
    unhandled_exception_handler,
    validation_exception_handler,
)
from app.core.logging import configure_logging, get_logger
from app.db.session import dispose_engine, init_engine
from app.services.ingestion.jobs.queue import build_job_queue
from app.services.storage.local import LocalStorage

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Settings are attached by create_app() so that an explicitly-passed
    # configuration (tests, embedded use) is honoured. Falling back to the
    # global singleton here would silently ignore the caller's settings.
    settings: Settings = getattr(app.state, "settings", None) or get_settings()

    configure_logging(settings.log_level, json_output=settings.env.value != "development")
    logger.info(
        "application_starting",
        app_name=settings.app_name,
        environment=settings.env.value,
        auth_configured=settings.auth_configured,
        embedding_provider=settings.embedding_provider,
        asr_provider=settings.asr_provider,
        ocr_provider=settings.ocr_provider,
    )

    # Engine construction does not open a connection; readiness proves the DB.
    init_engine(settings)

    app.state.settings = settings
    app.state.storage = LocalStorage(settings.storage_root)

    # Built once per process. Respect an injected queue (tests supply an inline
    # one bound to the test session) for the same reason as the verifier below.
    if getattr(app.state, "job_queue", None) is None:
        app.state.job_queue = build_job_queue(settings)
    else:
        logger.info("job_queue_injected", backend=app.state.job_queue.name)

    # Respect a verifier injected before startup (tests supply one with a
    # stubbed JWKS fetch). Building one unconditionally here would make every
    # test pay a real, failing network round trip to the Clerk JWKS endpoint.
    injected = getattr(app.state, "token_verifier", None)

    if injected is not None:
        logger.info("jwks_warm_skipped", reason="verifier_injected")
    elif settings.auth_configured:
        verifier = ClerkTokenVerifier(settings)
        app.state.token_verifier = verifier
        warmed = await verifier.jwks.warm()
        logger.info("jwks_warm", succeeded=warmed, key_count=verifier.jwks.key_count)
    else:
        app.state.token_verifier = None
        # Loud, because every protected route will now return 503. Better a
        # clear startup warning than a confusing 503 during a demo.
        logger.warning(
            "auth_not_configured_protected_routes_disabled",
            detail="Set AURA_CLERK_ISSUER to enable authenticated endpoints.",
        )

    try:
        yield
    finally:
        logger.info("application_stopping")
        await dispose_engine()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application. Accepts settings for testability."""
    settings = settings or get_settings()

    app = FastAPI(
        title="AUra API",
        description=(
            "AUra — conversational banking information assistant. "
            "Phase 2: authentication, tenant isolation, asynchronous ingestion, "
            "approved-source crawling, versioning and embedding. Retrieval and "
            "chat arrive in later phases."
        ),
        version="0.2.0",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    # Attach before the lifespan runs, so it uses these settings rather than
    # re-reading the global singleton.
    app.state.settings = settings

    # --- CORS --------------------------------------------------------------
    # Explicit allowlist only. There is no wildcard fallback: an empty list
    # means the middleware is not installed at all, so no cross-origin browser
    # request is permitted. Phase 0 SEC-08 was a `or "*"` fallback that made
    # the default deployment wildcard-CORS.
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
            max_age=600,
        )
    else:
        logger.warning("cors_no_origins_configured", detail="Browser clients blocked.")

    # --- Correlation ID + request size guard --------------------------------
    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Attach a correlation ID and reject oversized non-upload bodies.

        The upload route enforces its own (larger) streaming limit, so it is
        exempt here; this guard protects JSON endpoints from a large body being
        buffered before validation.
        """
        request.state.correlation_id = new_correlation_id()

        content_length = request.headers.get("content-length")
        is_upload = request.url.path.endswith("/documents") and request.method == "POST"
        if content_length and not is_upload:
            try:
                declared = int(content_length)
            except ValueError:
                declared = 0
            if declared > settings.max_request_bytes:
                return JSONResponse(
                    status_code=413,
                    content=error_body(
                        ErrorCode.PAYLOAD_TOO_LARGE,
                        "Request body is too large.",
                        request.state.correlation_id,
                    ),
                )

        response = await call_next(request)
        response.headers["X-Correlation-ID"] = request.state.correlation_id
        # Conservative hardening headers; this API serves JSON only.
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    # --- Exception handlers -------------------------------------------------
    app.add_exception_handler(AuraError, aura_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)

    # --- Routes -------------------------------------------------------------
    # Health is mounted twice: at /health/* for probes (stable across API
    # versions) and under /api/v1 for consistency.
    from app.api.v1.routes import health as health_routes

    app.include_router(health_routes.router)
    app.include_router(api_router, prefix="/api/v1")

    return app


app = create_app()
