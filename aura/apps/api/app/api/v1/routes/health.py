"""Health endpoints.

Phase 0 noted Cook_GPT's single `/` check verified only that the WSGI worker was
alive — the service reported healthy while completely unable to serve queries.
Liveness and readiness are split here:

* `/health/live` — the process is running. Never touches a dependency, so a
  database blip cannot cause an orchestrator to kill healthy containers.
* `/health/ready` — the process can serve traffic. Verifies the database *and*
  pgvector, and reports provider availability.

Neither leaks connection strings, credentials or stack traces. On failure the
response says which component is down and nothing more.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session

logger = get_logger(__name__)
router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", summary="Liveness probe")
async def liveness() -> dict[str, str]:
    """Process is up. No dependency is consulted."""
    return {"status": "alive"}


@router.get("/ready", summary="Readiness probe")
async def readiness(
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Verify the service can actually serve requests.

    Returns 200 when every required component is up, 503 otherwise. Optional
    capabilities (OCR, ASR) are reported but never fail the probe — they are
    deliberately switched off by default.
    """
    checks: dict[str, Any] = {}
    ready = True

    # --- Database -------------------------------------------------------
    try:
        await session.execute(text("SELECT 1"))
        checks["database"] = {"status": "up"}
    except Exception as exc:
        # Error *type* only. The exception text can carry host and credentials.
        logger.error("readiness_db_failed", error_type=type(exc).__name__)
        checks["database"] = {"status": "down"}
        ready = False

    # --- pgvector -------------------------------------------------------
    if checks.get("database", {}).get("status") == "up":
        try:
            result = await session.execute(
                text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
            )
            if result.scalar_one_or_none() is None:
                checks["pgvector"] = {"status": "missing"}
                ready = False
            else:
                checks["pgvector"] = {"status": "enabled"}
        except Exception as exc:
            logger.error("readiness_pgvector_failed", error_type=type(exc).__name__)
            checks["pgvector"] = {"status": "unknown"}
            ready = False
    else:
        checks["pgvector"] = {"status": "unknown"}

    # --- Authentication -------------------------------------------------
    # Not configured is reported, but does not fail readiness: the service can
    # still serve public routes, and protected routes fail closed with 503.
    checks["authentication"] = {
        "status": "configured" if settings.auth_configured else "not_configured",
        "test_override_enabled": settings.auth_test_override_enabled,
    }

    # --- Optional capabilities -----------------------------------------
    checks["embeddings"] = {
        "provider": settings.embedding_provider,
        "dimension": settings.embedding_dimension,
    }
    checks["transcription"] = {"provider": settings.asr_provider}
    checks["ocr"] = {"provider": settings.ocr_provider}

    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {"status": "ready" if ready else "not_ready", "checks": checks}
