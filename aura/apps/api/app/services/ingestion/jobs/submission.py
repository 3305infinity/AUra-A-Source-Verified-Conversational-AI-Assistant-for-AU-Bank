"""Job submission: create the row, then dispatch it.

Ordering is the whole point of this module.

The job row is created and **committed before** the message is published. The
reverse order has a real race: a worker can pick the message up and look for a
row that the submitting transaction has not committed yet, and the job appears
to vanish. Committing first costs an extra round trip and removes the failure
mode entirely.

Dispatch outcome is then recorded in a second transaction. If the broker is
down the job stays in the database as `QUEUE_FAILED` — visible, countable and
retryable — and the caller is told plainly that processing has not started. At
no point does a dispatch failure produce a success response, and at no point is
a document left with no job row.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import (
    ACTIVE_JOB_STATUSES,
    Document,
    IngestionJob,
    JobStatus,
    JobType,
    ProcessingStatus,
    Source,
)
from app.repositories.jobs import IngestionJobRepository
from app.services.ingestion.jobs.base import EnqueueOutcome, JobQueue

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class JobSubmission:
    job: IngestionJob
    created: bool
    outcome: EnqueueOutcome

    @property
    def queued(self) -> bool:
        return self.outcome.dispatched

    @property
    def status(self) -> JobStatus:
        return self.job.status


def document_idempotency_key(document_id: uuid.UUID) -> str:
    """One ingest job per document, for its whole life.

    A retry reuses this job rather than creating a second one, so `attempts`
    stays a true count of how many times the document has been processed and a
    permanently broken file cannot be retried forever while still looking
    healthy.
    """
    return f"document_ingest:{document_id}"


async def submit_document_ingest(
    *,
    session: AsyncSession,
    queue: JobQueue,
    settings: Settings,
    document: Document,
    owner_id: uuid.UUID,
) -> JobSubmission:
    """Create (or reuse) the ingest job for a document and dispatch it."""
    jobs = IngestionJobRepository(session)
    creation = await jobs.get_or_create(
        owner_id=owner_id,
        job_type=JobType.DOCUMENT_INGEST,
        idempotency_key=document_idempotency_key(document.id),
        document_id=document.id,
        max_attempts=settings.job_max_attempts,
    )
    job = creation.job

    # Visible to a worker before the message exists.
    await session.commit()

    outcome = await queue.enqueue_document_ingest(
        job_id=job.id, owner_id=owner_id, document_id=document.id
    )
    await _record_outcome(session, jobs, job, outcome)
    return JobSubmission(job=job, created=creation.created, outcome=outcome)


async def submit_source_crawl(
    *,
    session: AsyncSession,
    queue: JobQueue,
    settings: Settings,
    source: Source,
    owner_id: uuid.UUID,
) -> JobSubmission:
    """Create and dispatch a crawl job, unless one is already in flight.

    Crawl jobs are per-run, not per-source, because a source is fetched again
    and again over its life. The in-flight check is what stops a double-clicked
    refresh — or a scheduler tick overlapping a manual one — from fetching the
    same URL twice concurrently.
    """
    jobs = IngestionJobRepository(session)

    for status in (JobStatus.PENDING, JobStatus.QUEUED, JobStatus.PROCESSING):
        existing = await jobs.list_for_owner(
            owner_id, limit=1, status=status, source_id=source.id, job_type=JobType.SOURCE_CRAWL
        )
        if existing:
            in_flight = existing[0]
            logger.info(
                "crawl_job_already_in_flight",
                source_id=str(source.id),
                job_id=str(in_flight.id),
                status=in_flight.status.value,
            )
            return JobSubmission(
                job=in_flight,
                created=False,
                outcome=EnqueueOutcome(
                    dispatched=in_flight.status in ACTIVE_JOB_STATUSES,
                    broker_task_id=in_flight.broker_task_id,
                    reason="A crawl for this source is already in progress.",
                ),
            )

    creation = await jobs.get_or_create(
        owner_id=owner_id,
        job_type=JobType.SOURCE_CRAWL,
        # A fresh key per run: each crawl is a distinct unit of work with its
        # own attempt budget.
        idempotency_key=f"source_crawl:{source.id}:{uuid.uuid4()}",
        source_id=source.id,
        max_attempts=settings.job_max_attempts,
    )
    job = creation.job
    await session.commit()

    outcome = await queue.enqueue_source_crawl(
        job_id=job.id, owner_id=owner_id, source_id=source.id
    )
    await _record_outcome(session, jobs, job, outcome)
    return JobSubmission(job=job, created=creation.created, outcome=outcome)


async def _record_outcome(
    session: AsyncSession,
    jobs: IngestionJobRepository,
    job: IngestionJob,
    outcome: EnqueueOutcome,
) -> None:
    """Persist the dispatch result.

    The inline queue has already run the job to completion by the time we get
    here, so its terminal status must not be overwritten with `QUEUED`.
    """
    if outcome.executed_inline:
        await session.refresh(job)
        return

    if outcome.dispatched:
        await jobs.mark_queued(job, outcome.broker_task_id)
    else:
        await jobs.mark_queue_failed(job, outcome.reason or "Queue submission failed.")
        logger.warning(
            "job_queue_submission_failed", job_id=str(job.id), job_type=job.job_type.value
        )
    await session.commit()


def document_status_detail(document: Document, job: IngestionJob | None) -> dict[str, object]:
    """Combine document and job state into one honest status payload.

    Both are reported because they can legitimately disagree: a document can be
    `pending` while its job is `queue_failed`, and a user needs to see that the
    reason nothing is happening is the queue, not the file.
    """
    return {
        "document_id": str(document.id),
        "processing_status": document.processing_status.value,
        "processing_error": document.processing_error,
        "job": None
        if job is None
        else {
            "job_id": str(job.id),
            "status": job.status.value,
            "attempts": job.attempts,
            "max_attempts": job.max_attempts,
            "last_error": job.last_error,
            "next_retry_at": job.next_retry_at.isoformat() if job.next_retry_at else None,
        },
        "is_terminal": document.processing_status
        in {
            ProcessingStatus.COMPLETED,
            ProcessingStatus.FAILED,
            ProcessingStatus.PROVIDER_UNAVAILABLE,
        },
    }
