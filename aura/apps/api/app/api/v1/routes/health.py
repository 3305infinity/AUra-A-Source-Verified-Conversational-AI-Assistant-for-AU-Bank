"""Health endpoints.

Phase 0 noted Cook_GPT's single `/` check verified only that the WSGI worker was
alive — the service reported healthy while completely unable to serve queries.
Liveness and readiness are split here:

* `/health/live` — the process is running. Never touches a dependency, so a
  database blip cannot cause an orchestrator to kill healthy containers, and a
  model that will not load cannot cause a restart loop that reloads the same
  missing file forever.
* `/health/ready` — the process can actually serve traffic. Every *required*
  dependency is exercised, not described: a statement runs against the
  database, the schema version is compared with the migrations in this build,
  Redis is pinged when the configuration needs it, and the embedding provider
  runs a real inference.

The embedding check used to be `{"provider": settings.embedding_provider}` —
a string copied out of the configuration. A process with a missing model file
or a failed `torch` import reported exactly the same thing as a healthy one.
See `app/services/health/probes.py` for the caching that makes a real check
affordable.

**Dependency policy.** Required: database, pgvector, migrations, embeddings.
Required *conditionally*: Redis, when `job_queue='celery'` or
`rate_limit_backend='redis'` — otherwise reported as `not_required` and never
failing the probe. Never required: authentication (public routes still work and
protected ones fail closed), OCR and ASR, which are off by default.

Neither endpoint leaks connection strings, credentials or stack traces. On
failure the response says which component is down and what kind of failure it
was, and nothing more.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.services.health.probes import (
    EmbeddingReadinessProbe,
    ProbeResult,
    probe_database,
    probe_migrations,
    probe_pgvector,
    probe_redis,
)

logger = get_logger(__name__)
router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", summary="Liveness probe")
async def liveness() -> dict[str, str]:
    """Process is up. No dependency is consulted."""
    return {"status": "alive"}


def _embedding_probe(request: Request, settings: Settings) -> EmbeddingReadinessProbe:
    """Fetch the process-wide probe, creating one if the app did not.

    The lifespan installs it. The fallback keeps a directly-constructed test
    app working without having to replicate startup.
    """
    probe = getattr(request.app.state, "embedding_probe", None)
    if probe is None:
        probe = EmbeddingReadinessProbe(settings)
        request.app.state.embedding_probe = probe
    return probe


@router.get("/ready", summary="Readiness probe")
async def readiness(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Verify the service can actually serve requests.

    Returns 200 when every required component is usable, 503 otherwise.
    """
    checks: dict[str, Any] = {}
    blocking: list[str] = []

    def record(name: str, result: ProbeResult) -> ProbeResult:
        checks[name] = result.as_dict()
        if result.is_blocking:
            blocking.append(name)
        return result

    # --- Database, then everything that needs it ------------------------
    database = record("database", await probe_database(session))
    if database.status == "up":
        record("pgvector", await probe_pgvector(session))
        record("migrations", await probe_migrations(session))
    else:
        # Reporting these as "down" would blame the wrong component.
        checks["pgvector"] = ProbeResult("unknown").as_dict()
        checks["migrations"] = ProbeResult("unknown").as_dict()

    # --- Redis, only where the configuration needs it -------------------
    record("redis", await probe_redis(settings))

    # --- Embeddings: a real inference, cached ---------------------------
    record("embeddings", await _embedding_probe(request, settings).check())

    # --- Reported, never blocking ---------------------------------------
    checks["authentication"] = {
        "status": "configured" if settings.auth_configured else "not_configured",
        "test_override_enabled": settings.auth_test_override_enabled,
    }
    checks["transcription"] = {"provider": settings.asr_provider}
    checks["ocr"] = {"provider": settings.ocr_provider}

    ready = not blocking
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        logger.warning("readiness_not_ready", failing=sorted(blocking))

    return {"status": "ready" if ready else "not_ready", "checks": checks}
