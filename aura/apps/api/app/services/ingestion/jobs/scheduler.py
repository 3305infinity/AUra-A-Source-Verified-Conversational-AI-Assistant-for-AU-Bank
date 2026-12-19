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

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import ApprovalStatus, RefreshTrigger, Source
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


async def run_corpus_refresh(
    settings: Settings,
    *,
    owner_id: str,
    trigger: str,
    triggered_by: str | None,
    url_ids: Sequence[str],
) -> dict[str, Any]:
    """Execute one batch refresh inside a worker.

    Returns a JSON-serialisable summary rather than the report object, because
    this is a Celery task's return value. A refresh that is refused because one
    is already running reports that and is *not* an error — retrying would hit
    the same lock.
    """
    from app.services.ingestion.refresh import ConcurrentRefreshError, RefreshService

    owner = uuid.UUID(owner_id)
    selected = [uuid.UUID(value) for value in url_ids]

    async with session_scope() as session:
        service = RefreshService(session=session, settings=settings)
        try:
            report = await service.run(
                owner_id=owner,
                trigger=RefreshTrigger(trigger),
                triggered_by=triggered_by,
                only_url_ids=selected or None,
                max_urls=settings.crawl_refresh_max_urls,
            )
        except ConcurrentRefreshError:
            logger.info("refresh_already_running", owner_id=owner_id)
            return {"status": "already_running"}

    return {
        "status": report.status.value,
        "run_id": str(report.run_id),
        "discovered": report.urls_discovered,
        "eligible": report.urls_eligible,
        "crawled": report.urls_crawled,
        "changed": report.urls_changed,
        "unchanged": report.urls_unchanged,
        "failed": report.urls_failed,
        "indexed": report.documents_indexed,
        "pdfs_discovered": report.pdfs_discovered,
        "pdfs_indexed": report.pdfs_indexed,
        "embeddings_created": report.embeddings_created,
    }


async def schedule_due_refreshes(settings: Settings) -> int:
    """Start a refresh for every tenant whose corpus is past its interval.

    Cross-tenant by necessity — a scheduler has no authenticated user — and
    deliberately conservative: it dispatches, and the worker opens the run. A
    tenant already running a refresh is skipped without starting a second.

    "Due" is computed from the last run that *succeeded*, so a night of failed
    runs does not mark the corpus as fresh, and does not stop the next attempt
    either.
    """
    from app.repositories.inventory import RefreshRunRepository
    from app.services.ingestion.jobs.refresh_dispatch import dispatch_refresh

    interval = timedelta(hours=settings.crawl_default_frequency_hours)
    now = datetime.now(UTC)
    started = 0

    async with session_scope() as session:
        runs = RefreshRunRepository(session)
        owners = await _owners_with_crawlable_sources(session)

        for owner_id in owners:
            if await runs.active_run(owner_id) is not None:
                # Still working. Starting a second would be refused by the
                # database anyway; not dispatching avoids the noise.
                continue

            last = await runs.last_successful(owner_id)
            if (
                last is not None
                and last.finished_at is not None
                and now - last.finished_at < interval
            ):
                continue

            outcome = await dispatch_refresh(
                settings,
                owner_id=owner_id,
                trigger=RefreshTrigger.SCHEDULED.value,
                triggered_by=None,
            )
            if outcome.dispatched:
                started += 1
            else:
                logger.warning("scheduled_refresh_not_dispatched", reason=outcome.reason)

    return started


async def reap_stalled_refreshes(settings: Settings) -> int:
    """Mark runs whose worker stopped heartbeating as INTERRUPTED."""
    from app.repositories.inventory import RefreshRunRepository

    cutoff = timedelta(minutes=settings.crawl_run_stale_after_minutes)
    async with session_scope() as session:
        reaped = await RefreshRunRepository(session).reap_stalled(older_than=cutoff)
        await session.commit()
    return reaped


async def _owners_with_crawlable_sources(session: AsyncSession) -> list[uuid.UUID]:
    """Tenants that have at least one approved, crawl-enabled source.

    Scanning owners rather than a configured list means a new tenant is picked
    up automatically, and a tenant with nothing to crawl is never scheduled.
    """
    result = await session.execute(
        select(Source.owner_id)
        .where(
            Source.approval_status == ApprovalStatus.APPROVED,
            Source.is_active.is_(True),
            Source.crawl_enabled.is_(True),
        )
        .group_by(Source.owner_id)
    )
    return list(result.scalars().all())


def beat_schedule(settings: Settings) -> dict[str, dict[str, object]]:
    """Celery beat entries.

    The retry sweep runs often because a 60-second backoff should not wait five
    minutes to be honoured. The source scan runs every 15 minutes: per-source
    frequency is governed by `crawl_frequency_hours`, so a frequent tick simply
    checks whether anything is due — it does not increase crawl volume.
    """
    from app.services.ingestion.jobs.tasks import (
        TASK_DISPATCH_DUE_RETRIES,
        TASK_REAP_STALLED_REFRESHES,
        TASK_SCAN_DUE_SOURCES,
        TASK_SCHEDULE_DUE_REFRESH,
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
        # The 24-hour corpus guarantee. Like the source scan, this ticks often
        # and *checks* whether a refresh is due; the interval itself is
        # `crawl_default_frequency_hours`, so a frequent tick does not increase
        # crawl volume. Checking beats firing-on-schedule because a worker that
        # was down at the appointed minute still catches up on its next tick.
        "schedule-due-refresh": {
            "task": TASK_SCHEDULE_DUE_REFRESH,
            "schedule": 900.0,
            "options": {"queue": settings.celery_task_queue},
        },
        # Without this, a worker killed mid-refresh leaves a RUNNING row
        # holding the lock and every later refresh is refused forever.
        "reap-stalled-refreshes": {
            "task": TASK_REAP_STALLED_REFRESHES,
            "schedule": 300.0,
            "options": {"queue": settings.celery_task_queue},
        },
    }
