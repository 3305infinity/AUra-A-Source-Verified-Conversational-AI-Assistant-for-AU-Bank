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

import structlog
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
from app.core.hosts import HostValidationMiddleware
from app.core.logging import configure_logging, get_logger
from app.core.ratelimit import build_limiter
from app.core.widget_cors import WidgetCORSMiddleware
from app.db.session import dispose_engine, init_engine
from app.services.health.probes import EmbeddingReadinessProbe, redis_required
from app.services.ingestion.jobs.queue import build_job_queue
from app.services.storage.local import LocalStorage

logger = get_logger(__name__)


async def _rate_limit_redis(settings: Settings) -> object | None:
    """An async Redis client for the shared rate limiter, or None.

    Returns None — meaning "use the in-process limiter" — when the backend is
    not Redis, when redis-py is absent, or when the server does not answer a
    PING. Connecting lazily and discovering the failure on the first refused
    request would be worse: the limiter would fail open under exactly the load
    that made it matter, and the startup log would still say Redis.

    The PING is what makes `rate_limiter_ready` in the startup log mean
    something. Without it the log would report `RedisRateLimiter` for a host
    that does not exist.
    """
    if getattr(settings, "rate_limit_backend", "memory") != "redis":
        return None
    if not settings.rate_limit_enabled:
        return None

    try:
        from redis import asyncio as aioredis
    except ImportError:  # pragma: no cover - redis is a core dependency
        logger.warning("rate_limit_redis_unavailable", detail="redis-py is not installed.")
        return None

    client = aioredis.from_url(
        settings.redis_url,
        socket_connect_timeout=2,
        socket_timeout=2,
        health_check_interval=30,
    )
    try:
        await client.ping()
    except Exception as exc:
        # Degraded, not dead: `build_limiter` falls back to the in-process
        # limiter, which still bounds a single container. Logged at warning
        # because a shared limiter that is quietly per-process multiplies the
        # real ceiling by the number of replicas.
        logger.warning(
            "rate_limit_redis_unreachable",
            error_type=type(exc).__name__,
            detail="Falling back to the in-process limiter; it is NOT shared.",
        )
        await client.aclose()
        return None

    return client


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

    # One limiter per process, built here so it outlives individual requests.
    # The widget boundary is the only thing that consults it; see
    # `core/ratelimit.py` for why the first-party API is still unbounded.
    #
    # The Redis client is built here rather than inside `build_limiter` so the
    # limiter module stays free of a hard redis dependency and remains unit
    # testable with a fake. `redis_client=None` was passed unconditionally
    # until Request Y, which meant `rate_limit_backend=redis` quietly selected
    # the in-process limiter: the setting existed, the class existed, and
    # nothing connected the two. With one container that was invisible; with
    # two it would have doubled the real ceiling.
    if getattr(app.state, "rate_limiter", None) is None:
        app.state.rate_limiter = build_limiter(
            settings, redis_client=await _rate_limit_redis(settings)
        )
    logger.info(
        "rate_limiter_ready",
        backend=type(app.state.rate_limiter).__name__,
        widget_boundary=settings.widget_enabled,
    )

    # One probe per process, so a cached verdict is shared by every readiness
    # request rather than each one starting its own model load. Constructing it
    # does not load anything -- the first `/health/ready` call does.
    if getattr(app.state, "embedding_probe", None) is None:
        app.state.embedding_probe = EmbeddingReadinessProbe(settings)
    logger.info(
        "readiness_probes_ready",
        redis_required=redis_required(settings),
        embedding_ttl_seconds=settings.health_embedding_ttl_seconds,
    )

    try:
        yield
    finally:
        logger.info("application_stopping")
        probe = getattr(app.state, "embedding_probe", None)
        if probe is not None:
            await probe.aclose()
        # Close the limiter's connection pool before the engine, so a slow
        # Redis cannot hold shutdown open after the database is already gone.
        closer = getattr(getattr(app.state, "rate_limiter", None), "aclose", None)
        if callable(closer):
            try:
                await closer()
            except Exception as exc:  # pragma: no cover - shutdown is best effort
                logger.warning("rate_limiter_close_failed", error_type=type(exc).__name__)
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

    # Registered AFTER the global CORSMiddleware, which is what puts it
    # OUTSIDE it: Starlette prepends each `add_middleware` call to the stack,
    # so the last one registered is the first one to see a request.
    #
    # That ordering is load-bearing and was wrong on the first attempt. The
    # global middleware answers preflights itself, and it answers them with a
    # 400 for any origin outside its own static allowlist -- which is every
    # customer domain. With it on the outside, no widget preflight ever
    # reached the per-widget check. `TestCors` is what caught it.
    #
    # This middleware handles only `/api/v1/widget/...` and passes every other
    # path straight through, so first-party CORS behaviour is unchanged --
    # asserted by `test_first_party_paths_are_untouched_by_the_widget_middleware`.
    app.add_middleware(WidgetCORSMiddleware)

    # --- Correlation ID + request size guard --------------------------------
    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Attach a correlation ID and reject oversized non-upload bodies.

        The upload routes enforce their own (larger) streaming limit, so they
        are exempt here; this guard protects JSON endpoints from a large body
        being buffered before validation.

        There are two such routes, not one. `POST /documents` is the obvious
        one. `POST /admin/sources/{id}/import` is the authorised-content path —
        the way a bank's own PDFs enter the corpus without crawling — and it
        validates its own body against `max_upload_bytes` in
        `routes/admin.py`. Until it was listed here it inherited the 1 MB JSON
        ceiling, so importing a 4.3 MB schedule of charges returned 413 while
        the route that would have accepted it was never reached. Every
        document already in the corpus happened to be under 1 MB, which is why
        this went unnoticed.

        The correlation ID is also bound into structlog's context variables so
        that *every* log line emitted while handling this request carries it,
        not only the lines the exception handlers write. Without that binding
        `merge_contextvars` (see `core/logging.py`) has nothing to merge, and a
        user reporting the ID from an error envelope cannot be matched to the
        warning the failing component logged a few frames earlier.
        """
        correlation_id = new_correlation_id()
        request.state.correlation_id = correlation_id
        # `clear_contextvars` first: the worker's context is reused across
        # requests, so a key bound by a previous one would otherwise leak into
        # this request's log lines.
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(correlation_id=correlation_id)

        try:
            content_length = request.headers.get("content-length")
            path = request.url.path
            is_upload = request.method == "POST" and (
                path.endswith("/documents") or path.endswith("/import")
            )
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
                            correlation_id,
                        ),
                        headers={"X-Correlation-ID": correlation_id},
                    )

            response = await call_next(request)
            response.headers["X-Correlation-ID"] = correlation_id
            # Conservative hardening headers; this API serves JSON only.
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            return response
        finally:
            structlog.contextvars.clear_contextvars()

    # --- Host header --------------------------------------------------------
    # Registered last, which makes it outermost: Starlette prepends each
    # `add_middleware` call, so this is the first thing to see a request and a
    # hostname this deployment does not serve is refused before authentication,
    # rate limiting or body buffering. See `core/hosts.py` for why the nginx
    # template in front of it does not make this redundant.
    app.add_middleware(
        HostValidationMiddleware,
        allowed_hosts=settings.effective_allowed_hosts,
    )
    logger.info("host_validation_enabled", allowed_hosts=settings.effective_allowed_hosts)

    # Which corpus retrieval may see is the difference between a demo that
    # answers from approved AU Bank sources and one that answers from whatever
    # a developer uploaded. It is worth one line at startup rather than being
    # discoverable only by asking a question and reading the citations.
    logger.info(
        "corpus_mode_selected",
        corpus_mode=settings.effective_corpus_mode.value,
        configured=settings.corpus_mode.value if settings.corpus_mode else "derived-from-env",
    )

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
