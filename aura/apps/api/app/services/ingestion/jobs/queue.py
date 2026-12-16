"""Job queue implementations and the factory that selects one.

`CeleryJobQueue` dispatches **by task name**, so the web process never imports
the task module and therefore never needs the worker's dependencies (torch,
faster-whisper) loaded to accept an upload.

Every dispatch path converts a broker failure into `EnqueueOutcome(dispatched
=False, reason=...)` rather than letting it escape. The caller then records
`QUEUE_FAILED` and returns an accurate response. An exception escaping to the
request handler would produce a 500 *after* the document was already stored and
its row committed, leaving a user with no identifier for work that does exist.
"""

from __future__ import annotations

import asyncio
import uuid

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.ingestion.jobs.base import (
    DisabledJobQueue,
    EnqueueOutcome,
    JobQueue,
    QueueHealth,
)

logger = get_logger(__name__)

TASK_INGEST_DOCUMENT = "aura.ingest_document"
TASK_CRAWL_SOURCE = "aura.crawl_source"

#: Seconds to wait for a worker to answer a ping. Separate from the broker
#: socket timeout: the broker can answer instantly while every worker is busy.
_HEALTH_TIMEOUT = 2.0


class CeleryJobQueue(JobQueue):
    """Dispatches to Celery over Redis."""

    name = "celery"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._app = None  # built lazily; see _celery()

    def _celery(self):  # type: ignore[no-untyped-def]
        if self._app is None:
            from app.services.ingestion.jobs.celery_app import build_celery_app

            self._app = build_celery_app(self._settings)
        return self._app

    async def enqueue_document_ingest(
        self, *, job_id: uuid.UUID, owner_id: uuid.UUID, document_id: uuid.UUID
    ) -> EnqueueOutcome:
        return await self._send(TASK_INGEST_DOCUMENT, job_id, owner_id)

    async def enqueue_source_crawl(
        self, *, job_id: uuid.UUID, owner_id: uuid.UUID, source_id: uuid.UUID
    ) -> EnqueueOutcome:
        return await self._send(TASK_CRAWL_SOURCE, job_id, owner_id)

    async def _send(self, task_name: str, job_id: uuid.UUID, owner_id: uuid.UUID) -> EnqueueOutcome:
        """Send one message, off the event loop, with a bounded wait."""

        def _dispatch() -> str | None:
            result = self._celery().send_task(
                task_name,
                args=[str(job_id), str(owner_id)],
                queue=self._settings.celery_task_queue,
                # No publish retry on the request path. The broker socket
                # timeout (see celery_app.BROKER_SOCKET_TIMEOUT) is what bounds
                # this; wrapping it in `asyncio.wait_for` would not, because a
                # thread blocked in connect() cannot be cancelled and would
                # outlive the request.
                retry=False,
            )
            return str(result.id) if result is not None else None

        try:
            # kombu's publish is blocking; a thread keeps it off the loop.
            task_id = await asyncio.to_thread(_dispatch)
        except Exception as exc:
            # Broker down, auth failure, DNS — all the same from here: the work
            # is safe in the database and the response must say so.
            reason = (
                f"Could not submit to the job queue ({type(exc).__name__}). "
                "The job is recorded and can be retried."
            )
            logger.error(
                "job_dispatch_failed",
                task=task_name,
                job_id=str(job_id),
                error_type=type(exc).__name__,
            )
            return EnqueueOutcome(dispatched=False, reason=reason)

        logger.info("job_dispatched", task=task_name, job_id=str(job_id), broker_task_id=task_id)
        return EnqueueOutcome(dispatched=True, broker_task_id=task_id)

    async def health(self) -> QueueHealth:
        def _probe() -> QueueHealth:
            app = self._celery()
            try:
                connection = app.connection()
                connection.ensure_connection(max_retries=0, timeout=_HEALTH_TIMEOUT)
                connection.release()
            except Exception as exc:
                return QueueHealth(
                    backend=self.name,
                    broker_reachable=False,
                    detail=f"Broker unreachable ({type(exc).__name__}).",
                )

            try:
                replies = app.control.ping(timeout=_HEALTH_TIMEOUT) or []
            except Exception as exc:
                return QueueHealth(
                    backend=self.name,
                    broker_reachable=True,
                    worker_count=0,
                    detail=f"Broker reachable; worker ping failed ({type(exc).__name__}).",
                )

            names = tuple(sorted(name for reply in replies for name in reply))
            return QueueHealth(
                backend=self.name,
                broker_reachable=True,
                worker_count=len(names),
                workers=names,
                detail=None if names else "Broker reachable but no workers responded.",
            )

        try:
            # Bounded by the broker socket timeout inside `_probe`, for the
            # same reason dispatch is: an uncancellable thread needs the
            # underlying operation to time out, not a race around it.
            return await asyncio.to_thread(_probe)
        except Exception as exc:
            return QueueHealth(
                backend=self.name,
                broker_reachable=False,
                detail=f"Health probe failed ({type(exc).__name__}).",
            )


class InlineJobQueue(JobQueue):
    """Runs jobs synchronously, in-process.

    For local development without Redis, and for tests that need the full
    pipeline to execute against the test database. `Settings` refuses this in
    production, because running extraction and embedding inside a request is
    precisely what Step 2 exists to stop.

    This is not a stand-in for a worker and no test treats its success as
    evidence that Celery dispatch works — that is covered separately by
    `tests/integration/test_celery_dispatch.py`, which is skipped when Redis is
    absent rather than quietly passing.
    """

    name = "inline"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _runner(self):  # type: ignore[no-untyped-def]
        from app.db.session import get_sessionmaker
        from app.services.ingestion.jobs.runner import JobRunner

        return JobRunner(sessionmaker=get_sessionmaker(), settings=self._settings)

    async def enqueue_document_ingest(
        self, *, job_id: uuid.UUID, owner_id: uuid.UUID, document_id: uuid.UUID
    ) -> EnqueueOutcome:
        return await self._run(job_id, owner_id)

    async def enqueue_source_crawl(
        self, *, job_id: uuid.UUID, owner_id: uuid.UUID, source_id: uuid.UUID
    ) -> EnqueueOutcome:
        return await self._run(job_id, owner_id)

    async def _run(self, job_id: uuid.UUID, owner_id: uuid.UUID) -> EnqueueOutcome:
        try:
            result = await self._runner().run(job_id, owner_id)
        except Exception as exc:
            # The runner already recorded the failure against the job; this is
            # only about what the *caller* is told.
            logger.error("inline_job_failed", job_id=str(job_id), error_type=type(exc).__name__)
            return EnqueueOutcome(
                dispatched=False,
                reason=f"Inline processing failed ({type(exc).__name__}).",
                executed_inline=True,
            )
        return EnqueueOutcome(
            dispatched=True,
            broker_task_id=f"inline:{result.status.value}",
            executed_inline=True,
        )

    async def health(self) -> QueueHealth:
        return QueueHealth(
            backend=self.name,
            broker_reachable=True,
            worker_count=1,
            detail="Inline execution — no broker, no worker. Not for production.",
        )


def build_job_queue(settings: Settings) -> JobQueue:
    """Select the configured queue. No implicit fallback."""
    queue: JobQueue
    match settings.job_queue:
        case "celery":
            queue = CeleryJobQueue(settings)
        case "inline":
            if settings.is_production:
                # Belt and braces; Settings validation already refuses this.
                raise ValueError("job_queue='inline' must never be used in production.")
            queue = InlineJobQueue(settings)
        case _:
            queue = DisabledJobQueue()

    logger.info("job_queue_selected", backend=queue.name)
    return queue
