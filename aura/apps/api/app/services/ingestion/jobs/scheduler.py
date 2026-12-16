"""Periodic scheduling (Phase 2 Step 11).

Two jobs run on a timer:

* `dispatch_due_retries` — moves jobs whose backoff window has elapsed back onto
  the queue. Retries are scheduled in the database rather than in the broker's
  own retry mechanism, so something must move them; this is that something.
* `enqueue_due_sources` — refreshes sources whose interval has elapsed.

`enqueue_due_sources` is a **refresher, not a crawler**. It only ever considers
sources a human registered, that an administrator approved, that are active, and
that have crawling explicitly enabled. It never follows a link, never discovers
a URL and never expands its own working set — Step 11 forbids a broad crawler
across the bank's site, and the way to guarantee that is to have no
link-following code at all.

Both functions are necessarily cross-tenant: a scheduler has no authenticated
user. They select rows for dispatch only, and every unit of work they dispatch
executes under the `owner_id` recorded on its own row.
"""

from __future__ import annotations

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.session import session_scope
from app.repositories.jobs import IngestionJobRepository
from app.repositories.sources import SourceRepository
from app.services.ingestion.jobs.queue import build_job_queue
from app.services.ingestion.jobs.submission import submit_source_crawl

logger = get_logger(__name__)

#: Bound on one scheduler tick. A backlog is worked through over several ticks
#: rather than dumped onto the broker in a single burst.
_BATCH_LIMIT = 50


async def dispatch_due_retries(settings: Settings, *, limit: int = _BATCH_LIMIT) -> int:
    """Re-dispatch jobs whose retry time has arrived. Returns the count sent."""
    queue = build_job_queue(settings)
    dispatched = 0

    async with session_scope() as session:
        jobs = IngestionJobRepository(session)
        due = await jobs.due_retries(limit=limit)

        for job in due:
            await jobs.reset_for_retry(job)
            await session.commit()

            if job.document_id is not None:
                outcome = await queue.enqueue_document_ingest(
                    job_id=job.id, owner_id=job.owner_id, document_id=job.document_id
                )
            elif job.source_id is not None:
                outcome = await queue.enqueue_source_crawl(
                    job_id=job.id, owner_id=job.owner_id, source_id=job.source_id
                )
            else:  # pragma: no cover - forbidden by ck_ingestion_jobs_single_target
                continue

            if outcome.executed_inline:
                await session.refresh(job)
            elif outcome.dispatched:
                await jobs.mark_queued(job, outcome.broker_task_id)
                dispatched += 1
            else:
                # Still broken. Leave it QUEUE_FAILED rather than looping on a
                # dead broker; the next tick will find it again.
                await jobs.mark_queue_failed(job, outcome.reason or "Retry dispatch failed.")
            await session.commit()

    if dispatched:
        logger.info("retries_dispatched", count=dispatched)
    return dispatched


async def enqueue_due_sources(settings: Settings, *, limit: int = _BATCH_LIMIT) -> int:
    """Enqueue crawls for approved, active, crawl-enabled sources that are due."""
    queue = build_job_queue(settings)
    enqueued = 0

    async with session_scope() as session:
        sources = SourceRepository(session)
        due = await sources.due_for_crawl(limit=limit)

        for source in due:
            submission = await submit_source_crawl(
                session=session,
                queue=queue,
                settings=settings,
                source=source,
                owner_id=source.owner_id,
            )
            if submission.created:
                enqueued += 1

    if enqueued:
        logger.info("due_sources_enqueued", count=enqueued)
    return enqueued


def beat_schedule(settings: Settings) -> dict[str, dict[str, object]]:
    """Celery beat entries.

    The retry sweep runs often because a 60-second backoff should not wait five
    minutes to be honoured. The source scan runs every 15 minutes: per-source
    frequency is governed by `crawl_frequency_hours`, so a frequent tick simply
    checks whether anything is due — it does not increase crawl volume.
    """
    from app.services.ingestion.jobs.tasks import (
        TASK_DISPATCH_DUE_RETRIES,
        TASK_SCAN_DUE_SOURCES,
    )

    return {
        "dispatch-due-retries": {
            "task": TASK_DISPATCH_DUE_RETRIES,
            "schedule": 30.0,
            "options": {"queue": settings.celery_task_queue},
        },
        "scan-due-sources": {
            "task": TASK_SCAN_DUE_SOURCES,
            "schedule": 900.0,
            "options": {"queue": settings.celery_task_queue},
        },
    }
