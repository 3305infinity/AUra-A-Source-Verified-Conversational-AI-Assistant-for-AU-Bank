"""Celery task definitions.

Deliberately thin. Each task resolves the worker context, submits one coroutine
to the worker's event loop, and returns a small JSON-serialisable summary. All
decision-making lives in `JobRunner`, so the worker and the inline queue execute
identical logic.

Task names are stable strings (`aura.ingest_document`, not a Python path).
The API dispatches by name and never imports the task function, so a web process
does not need Celery's task registry — or the worker's dependencies — loaded.

Retries are *not* delegated to Celery's `self.retry`. The job row owns the retry
schedule, because a retry recorded only in the broker is invisible to the API,
to the admin status endpoint, and to an operator reading the database.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.core.logging import get_logger
from app.services.ingestion.jobs.celery_app import celery_app, worker_context, worker_loop
from app.services.ingestion.jobs.runner import JobNotFoundError, JobRunner

logger = get_logger(__name__)

TASK_INGEST_DOCUMENT = "aura.ingest_document"
TASK_CRAWL_SOURCE = "aura.crawl_source"
TASK_SCAN_DUE_SOURCES = "aura.scan_due_sources"
TASK_DISPATCH_DUE_RETRIES = "aura.dispatch_due_retries"
TASK_REFRESH_CORPUS = "aura.refresh_corpus"
TASK_SCHEDULE_DUE_REFRESH = "aura.schedule_due_refresh"
TASK_REAP_STALLED_REFRESHES = "aura.reap_stalled_refreshes"


def _runner() -> JobRunner:
    from app.db.session import get_sessionmaker

    settings = worker_context.ensure()
    return JobRunner(sessionmaker=get_sessionmaker(), settings=settings)


def _execute(job_id: str, owner_id: str, kind: str) -> dict[str, Any]:
    """Shared task body: run the job and summarise the outcome."""
    runner = _runner()
    try:
        result = worker_loop.submit(
            runner.run(uuid.UUID(job_id), uuid.UUID(owner_id)),
            timeout=None,
        )
    except JobNotFoundError:
        # The job was deleted (or its tenant was) between dispatch and pickup.
        # Nothing to do and nothing to retry; returning quietly is correct and
        # raising would requeue a message that can never succeed.
        logger.warning("task_job_missing", job_id=job_id, kind=kind)
        return {"job_id": job_id, "status": "missing"}

    return {
        "job_id": str(result.job_id),
        "status": result.status.value,
        "retry_scheduled": result.retry_scheduled,
        "detail": result.detail,
    }


@celery_app.task(name=TASK_INGEST_DOCUMENT, bind=True)
def ingest_document_task(self: Any, job_id: str, owner_id: str) -> dict[str, Any]:
    """Process one uploaded document end to end."""
    logger.info("task_received", task=TASK_INGEST_DOCUMENT, job_id=job_id, task_id=self.request.id)
    return _execute(job_id, owner_id, "document")


@celery_app.task(name=TASK_CRAWL_SOURCE, bind=True)
def crawl_source_task(self: Any, job_id: str, owner_id: str) -> dict[str, Any]:
    """Fetch an approved source and version its content."""
    logger.info("task_received", task=TASK_CRAWL_SOURCE, job_id=job_id, task_id=self.request.id)
    return _execute(job_id, owner_id, "crawl")


@celery_app.task(name=TASK_DISPATCH_DUE_RETRIES, ignore_result=True)
def dispatch_due_retries_task() -> dict[str, Any]:
    """Re-dispatch jobs whose backoff window has elapsed.

    Retries live in the database rather than in the broker's own retry queue, so
    something has to move them back. That is this task, run periodically by
    Celery beat.
    """
    from app.services.ingestion.jobs.scheduler import dispatch_due_retries

    settings = worker_context.ensure()
    count = worker_loop.submit(dispatch_due_retries(settings))
    logger.info("due_retries_dispatched", count=count)
    return {"dispatched": count}


@celery_app.task(name=TASK_SCAN_DUE_SOURCES, ignore_result=True)
def scan_due_sources_task() -> dict[str, Any]:
    """Enqueue crawls for sources whose refresh interval has elapsed.

    Only sources that are approved, active and explicitly crawl-enabled are
    considered. This never discovers new URLs — it refreshes a registry that a
    human populated (Step 11).
    """
    from app.services.ingestion.jobs.scheduler import enqueue_due_sources

    settings = worker_context.ensure()
    count = worker_loop.submit(enqueue_due_sources(settings))
    logger.info("due_sources_enqueued", count=count)
    return {"enqueued": count}


@celery_app.task(name=TASK_REFRESH_CORPUS, bind=True)
def refresh_corpus_task(
    self: Any,
    owner_id: str,
    trigger: str,
    triggered_by: str | None = None,
    url_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Run one batch refresh: discover, crawl, detect change, index.

    The `refresh_runs` row is opened here rather than by the dispatcher. If the
    broker had refused the message after a row was created, the run lock would
    be held by work nobody was going to do.

    A refresh that is already running is not an error worth retrying: the
    refusal is reported and the message is consumed, because retrying would
    simply be refused again by the same partial unique index.
    """
    from app.services.ingestion.jobs.scheduler import run_corpus_refresh

    logger.info("task_received", task=TASK_REFRESH_CORPUS, task_id=self.request.id)
    settings = worker_context.ensure()
    return worker_loop.submit(
        run_corpus_refresh(
            settings,
            owner_id=owner_id,
            trigger=trigger,
            triggered_by=triggered_by,
            url_ids=url_ids or [],
        ),
        timeout=None,
    )


@celery_app.task(name=TASK_SCHEDULE_DUE_REFRESH, ignore_result=True)
def schedule_due_refresh_task() -> dict[str, Any]:
    """Start a refresh for any tenant whose corpus is older than its interval.

    This is the 24-hour guarantee. It is a *scan*, not a timer: asking "is the
    last successful refresh older than the interval?" survives worker restarts,
    missed ticks and clock changes, where a timer that has to fire at the right
    moment does not.
    """
    from app.services.ingestion.jobs.scheduler import schedule_due_refreshes

    settings = worker_context.ensure()
    started = worker_loop.submit(schedule_due_refreshes(settings))
    if started:
        logger.info("refreshes_scheduled", count=started)
    return {"started": started}


@celery_app.task(name=TASK_REAP_STALLED_REFRESHES, ignore_result=True)
def reap_stalled_refreshes_task() -> dict[str, Any]:
    """Close refresh runs whose worker died, so the lock is not held forever.

    Only ever moves a run out of RUNNING and into INTERRUPTED. It cannot
    produce a success, so the worst a bug here can do is release a lock early.
    """
    from app.services.ingestion.jobs.scheduler import reap_stalled_refreshes

    settings = worker_context.ensure()
    reaped = worker_loop.submit(reap_stalled_refreshes(settings))
    if reaped:
        logger.warning("stalled_refreshes_reaped", count=reaped)
    return {"reaped": reaped}
