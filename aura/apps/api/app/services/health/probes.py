"""Readiness probes that actually exercise the dependencies they report on.

## Why this exists

The first version of `/health/ready` verified the database and pgvector, then
*reported* the embedding provider by echoing configuration:

    checks["embeddings"] = {"provider": settings.embedding_provider, ...}

Nothing touched the provider. A process whose model file was missing, whose
`torch` import failed, or which had been OOM-killed mid-inference reported
`"provider": "bge_m3"` and a 200, because the string in the settings object was
still there. That is the same failure Phase 0 recorded against Cook_GPT, one
layer further in: the probe asserted a *configuration*, not a *capability*.

## The cost that shapes the design

A representative embedding is not free, and the first one is very expensive:
BGE-M3 is ~2.2 GB and takes tens of seconds to load. A probe that embedded on
every call would make readiness the most expensive endpoint in the service and
would let an orchestrator polling every 10s keep a core pegged.

So the verdict is cached with an explicit freshness policy:

* a **success** is trusted for `ttl_seconds` (default 300s). A provider that
  worked 30 seconds ago has not silently lost its weights.
* a **failure** is retried after `failure_ttl_seconds` (default 30s), so
  recovery is noticed quickly without hammering a broken dependency.
* the probe runs at most **once at a time**; concurrent callers share the
  in-flight result rather than starting a second model load.

## Why readiness may answer before the probe finishes

The very first probe has to load the model. Blocking the HTTP response for a
minute would make the probe itself look like a hang, and an orchestrator would
kill the container that is busy becoming healthy. Instead the probe runs as a
background task and the caller waits only `timeout_seconds` (default 2s) for
it. If it has not finished, readiness reports `initialising` and returns 503 --
"not ready yet, ask again", which is exactly what a readiness probe is for.

Liveness never consults any of this. A model that will not load must not cause
an orchestrator to restart a process that is running fine; restarting it would
only load the same missing file again.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)

ProbeStatus = Literal["up", "down", "initialising", "not_required", "unknown"]

#: The text embedded to prove the provider can run inference. Deliberately
#: short and non-sensitive: it reaches the model, and on a hosted provider it
#: would reach a third party.
PROBE_TEXT = "readiness probe"


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """One dependency's verdict.

    `detail` is written for an operator reading a 503 body. It never carries a
    connection string, credential, file path or stack trace -- a readiness
    endpoint is typically the least authenticated route in the service.
    """

    status: ProbeStatus
    detail: str | None = None
    latency_ms: float | None = None
    checked_at: float | None = None

    @property
    def is_blocking(self) -> bool:
        """Whether this result should hold the service out of rotation."""
        return self.status in ("down", "initialising", "unknown")

    def as_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {"status": self.status}
        if self.detail is not None:
            body["detail"] = self.detail
        if self.latency_ms is not None:
            body["latency_ms"] = round(self.latency_ms, 1)
        return body


# --------------------------------------------------------------------------- #
# Dependency policy
# --------------------------------------------------------------------------- #


def redis_required(settings: Settings) -> bool:
    """Whether this process genuinely needs Redis to serve traffic.

    Redis is not unconditionally required. A single-process deployment running
    `job_queue='inline'` or `'disabled'` with the in-memory rate limiter serves
    every request correctly without it, and failing readiness for an unused
    dependency would take a working service out of rotation.

    It *is* required when either of these is configured:

    * `job_queue='celery'` -- ingestion is dispatched through the broker, so a
      dead Redis means uploads are silently accepted and never processed.
    * `rate_limit_backend='redis'` -- the limiter is the security control in
      front of every public widget route. Without its backend it is either
      inert or per-process, and both are a materially different service from
      the one that was configured.
    """
    return settings.job_queue == "celery" or settings.rate_limit_backend == "redis"


# --------------------------------------------------------------------------- #
# Database and migrations
# --------------------------------------------------------------------------- #


async def probe_database(session: AsyncSession) -> ProbeResult:
    """Confirm the connection pool can execute a statement."""
    started = time.perf_counter()
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:
        # Error *type* only in the body. The exception text routinely carries
        # the host, the user and sometimes the password.
        logger.error("readiness_db_failed", error_type=type(exc).__name__, error=str(exc))
        return ProbeResult("down", detail="The database did not answer.")
    return ProbeResult("up", latency_ms=(time.perf_counter() - started) * 1000)


async def probe_pgvector(session: AsyncSession) -> ProbeResult:
    """Confirm the `vector` extension is installed in *this* database."""
    try:
        result = await session.execute(text("SELECT 1 FROM pg_extension WHERE extname='vector'"))
        if result.scalar_one_or_none() is None:
            return ProbeResult("down", detail="The pgvector extension is not installed.")
    except Exception as exc:
        logger.error("readiness_pgvector_failed", error_type=type(exc).__name__, error=str(exc))
        return ProbeResult("unknown", detail="The pgvector extension could not be checked.")
    return ProbeResult("up")


_EXPECTED_HEADS: tuple[str, ...] | None = None


def expected_migration_heads(migrations_dir: Path | None = None) -> tuple[str, ...]:
    """Head revision(s) of the migration scripts shipped in this image.

    Read from the scripts on disk rather than hard-coded, so adding a migration
    cannot leave a constant behind and make the check quietly wrong. Computed
    once: the directory does not change while the process runs.
    """
    global _EXPECTED_HEADS
    if _EXPECTED_HEADS is not None:
        return _EXPECTED_HEADS

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = migrations_dir or _find_migrations_dir()
    config = Config()
    config.set_main_option("script_location", str(root))
    _EXPECTED_HEADS = tuple(sorted(ScriptDirectory.from_config(config).get_heads()))
    return _EXPECTED_HEADS


def _find_migrations_dir() -> Path:
    """Locate `migrations/` by walking up from this file.

    A fixed number of `.parent` hops silently resolves to the wrong directory
    if the package is ever moved or installed, and the failure looks like
    "migrations could not be read" rather than "the path is wrong". Searching
    for the `env.py` that marks a real Alembic tree cannot drift that way.
    """
    for candidate in Path(__file__).resolve().parents:
        migrations = candidate / "migrations"
        if (migrations / "env.py").is_file():
            return migrations
    raise FileNotFoundError("no migrations/env.py found above app/services/health")


async def probe_migrations(session: AsyncSession) -> ProbeResult:
    """Confirm the database schema matches the code's expectation.

    A process serving against an older schema is the most damaging kind of
    half-working: most routes answer normally and the few touching a new column
    fail at runtime, long after the deploy that caused it.
    """
    try:
        expected = expected_migration_heads()
    except Exception as exc:
        logger.error("readiness_migration_heads_failed", error_type=type(exc).__name__)
        return ProbeResult("unknown", detail="Migration scripts could not be read.")

    try:
        result = await session.execute(text("SELECT version_num FROM alembic_version"))
        applied = tuple(sorted(row[0] for row in result.fetchall()))
    except Exception as exc:
        logger.error("readiness_migrations_failed", error_type=type(exc).__name__, error=str(exc))
        return ProbeResult("down", detail="The schema version could not be read.")

    if not applied:
        return ProbeResult("down", detail="No migration has been applied.")
    if applied != expected:
        # Revision ids are not secrets -- they are in the repository -- and an
        # operator cannot act on "mismatch" alone.
        logger.error("readiness_migration_mismatch", applied=applied, expected=expected)
        return ProbeResult(
            "down",
            detail=f"Schema is at {','.join(applied)}; this build expects {','.join(expected)}.",
        )
    return ProbeResult("up", detail=",".join(applied))


# --------------------------------------------------------------------------- #
# Redis
# --------------------------------------------------------------------------- #


async def probe_redis(settings: Settings) -> ProbeResult:
    """PING the broker/limiter backend, when the configuration needs one."""
    if not redis_required(settings):
        return ProbeResult(
            "not_required",
            detail=(
                f"job_queue={settings.job_queue}, "
                f"rate_limit_backend={settings.rate_limit_backend}"
            ),
        )

    started = time.perf_counter()
    client = None
    try:
        import redis.asyncio as redis_asyncio

        client = redis_asyncio.from_url(
            settings.effective_broker_url,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
        )
        await client.ping()
    except Exception as exc:
        # The URL carries credentials; never echo it.
        logger.error("readiness_redis_failed", error_type=type(exc).__name__, error=str(exc))
        return ProbeResult("down", detail="Redis did not answer.")
    finally:
        if client is not None:
            # Closing must never turn a successful PING into a failure.
            with contextlib.suppress(Exception):  # pragma: no cover
                await client.aclose()
    return ProbeResult("up", latency_ms=(time.perf_counter() - started) * 1000)


# --------------------------------------------------------------------------- #
# Embeddings
# --------------------------------------------------------------------------- #


class EmbeddingReadinessProbe:
    """Caches the verdict of a real embedding call.

    One instance lives on `app.state` for the lifetime of the process. State is
    held on the instance rather than in module globals so that a test building
    a second app does not inherit the first one's verdict.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        embed: Callable[[], Awaitable[int]] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._clock = clock
        self._embed = embed or self._default_embed
        self._result: ProbeResult = ProbeResult("unknown", detail="Not yet probed.")
        self._checked_at: float | None = None
        self._task: asyncio.Task[ProbeResult] | None = None
        self._lock = asyncio.Lock()

    # -- the actual inference ------------------------------------------- #

    async def _default_embed(self) -> int:
        """Embed one short string, off the event loop. Returns the dimension."""
        from app.services.embeddings.factory import get_embedding_provider

        def run() -> int:
            provider = get_embedding_provider(self._settings)
            result = provider.embed_query(PROBE_TEXT)
            if not result.vectors or not result.vectors[0]:
                raise RuntimeError("the provider returned no vector")
            return len(result.vectors[0])

        return await asyncio.to_thread(run)

    # -- freshness ------------------------------------------------------- #

    def _is_fresh(self) -> bool:
        if self._checked_at is None:
            return False
        age = self._clock() - self._checked_at
        if self._result.status == "up":
            return age < self._settings.health_embedding_ttl_seconds
        if self._result.status == "down":
            return age < self._settings.health_embedding_failure_ttl_seconds
        return False

    async def _run(self) -> ProbeResult:
        started = time.perf_counter()
        try:
            dimension = await self._embed()
        except Exception as exc:
            # Distinguish the actionable failures. The *message* goes to the
            # log; the body gets a short, path-free summary.
            name = type(exc).__name__
            logger.error(
                "readiness_embedding_failed",
                error_type=name,
                error=str(exc),
                cause_type=type(exc.__cause__).__name__ if exc.__cause__ else None,
            )
            if name in ("ModelLoadError", "OSError", "FileNotFoundError"):
                detail = "The embedding model could not be loaded."
            elif name in ("ImportError", "ModuleNotFoundError"):
                detail = "An embedding dependency is not installed."
            elif name in ("MemoryError", "RuntimeError"):
                detail = "The embedding provider failed to run inference."
            else:
                detail = "The embedding provider is unavailable."
            result = ProbeResult("down", detail=detail)
        else:
            expected = self._settings.embedding_dimension
            if dimension != expected:
                # A wrong width is worse than an outage: the vectors are
                # accepted and are silently incomparable with what is stored.
                logger.error(
                    "readiness_embedding_dimension_mismatch",
                    produced=dimension,
                    expected=expected,
                )
                result = ProbeResult(
                    "down",
                    detail=f"The provider returned {dimension} dimensions, expected {expected}.",
                )
            else:
                result = ProbeResult(
                    "up",
                    detail=f"{self._settings.embedding_provider}/{dimension}d",
                    latency_ms=(time.perf_counter() - started) * 1000,
                )

        self._result = result
        self._checked_at = self._clock()
        return result

    async def check(self) -> ProbeResult:
        """Return a fresh verdict, waiting only briefly for a slow first load."""
        if self._is_fresh():
            return self._result

        async with self._lock:
            # Re-check: another caller may have refreshed while we waited.
            if self._is_fresh():
                return self._result
            if self._task is None or self._task.done():
                self._task = asyncio.create_task(self._run())
            task = self._task

        try:
            return await asyncio.wait_for(
                asyncio.shield(task),
                timeout=self._settings.health_embedding_timeout_seconds,
            )
        except TimeoutError:
            # Still loading. Leave the task running -- cancelling it would
            # restart a multi-gigabyte load on the next probe and never finish.
            return ProbeResult(
                "initialising",
                detail="The embedding model is still loading.",
            )

    async def aclose(self) -> None:
        """Cancel an in-flight probe at shutdown."""
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            # Shutdown is best effort: a model load that refuses to unwind must
            # not hold the process open or raise out of the lifespan.
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
