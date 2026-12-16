"""Job execution.

One implementation, used by both the Celery worker and the inline queue, so the
two cannot drift. Celery's task function is a thin wrapper that owns an event
loop; everything meaningful happens here.

Session discipline
------------------
The work runs in one transaction. If it raises, that transaction is rolled back
and the bookkeeping (job status, error row) is written in a **separate** session
— a rolled-back session cannot be used to record why it rolled back, and trying
is a classic way to lose the error entirely.

Idempotency
-----------
`run_document_ingest` is safe to run repeatedly. The pipeline clears a
document's existing chunks and embeddings before writing new ones, so a retry
after a partial failure converges on the same state rather than appending a
second set of chunks. Step 2 requires this and
`tests/integration/test_jobs.py::test_reprocessing_is_idempotent` proves it.

Retry policy
------------
Exponential backoff, capped. Attempts are bounded by the job's `max_attempts`,
which is set from configuration at creation time, so changing the default later
does not retroactively grant more attempts to jobs already in flight.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import IngestionJob, JobStatus, JobType, ProcessingStatus, VersionStatus
from app.repositories.documents import DocumentRepository
from app.repositories.jobs import IngestionJobRepository, ProcessingErrorRepository
from app.repositories.source_versions import SourceVersionRepository
from app.repositories.sources import SourceRepository

if TYPE_CHECKING:
    from app.services.ingestion.pipeline import IngestionOutcome

logger = get_logger(__name__)


class JobNotFoundError(Exception):
    """The job row is gone. Not retryable — there is nothing to retry."""


class PermanentJobError(Exception):
    """A failure that retrying cannot fix.

    Raised for conditions like "the document no longer exists" or "no extractor
    handles this type". Retrying these burns worker capacity and fills the error
    log with identical rows while never succeeding, so they skip straight to
    FAILED.
    """


@dataclass(frozen=True, slots=True)
class JobResult:
    job_id: uuid.UUID
    status: JobStatus
    detail: dict[str, object]
    retry_scheduled: bool = False
    message: str | None = None


def compute_backoff_seconds(attempt: int, settings: Settings) -> int:
    """Exponential backoff, capped.

    attempt 1 -> base, 2 -> 2x, 3 -> 4x ... bounded by the configured maximum.
    Capping matters: without it a `max_attempts` of 8 would schedule the last
    retry 2 hours out on a 60 s base, long after an operator has given up
    waiting.
    """
    exponent = max(0, attempt - 1)
    # Bound the shift before computing it; 2 ** 10_000 is a real hazard.
    exponent = min(exponent, 16)
    delay = settings.job_retry_backoff_seconds * (2**exponent)
    return int(min(delay, settings.job_retry_backoff_max_seconds))


class JobRunner:
    """Executes ingestion jobs against the database."""

    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._settings = settings

    # ------------------------------------------------------------------ #
    # Entry points
    # ------------------------------------------------------------------ #

    async def run(self, job_id: uuid.UUID, owner_id: uuid.UUID) -> JobResult:
        """Run a job, dispatching on its recorded type."""
        async with self._sessionmaker() as session:
            job = await IngestionJobRepository(session).get_for_owner(job_id, owner_id)
            if job is None:
                raise JobNotFoundError(f"job {job_id} not found for this owner")
            job_type = job.job_type

        if job_type is JobType.DOCUMENT_INGEST:
            return await self.run_document_ingest(job_id, owner_id)
        if job_type is JobType.SOURCE_CRAWL:
            return await self.run_source_crawl(job_id, owner_id)
        raise PermanentJobError(f"unknown job type: {job_type}")

    async def run_document_ingest(self, job_id: uuid.UUID, owner_id: uuid.UUID) -> JobResult:
        return await self._execute(job_id, owner_id, self._do_document_ingest)

    async def run_source_crawl(self, job_id: uuid.UUID, owner_id: uuid.UUID) -> JobResult:
        return await self._execute(job_id, owner_id, self._do_source_crawl)

    # ------------------------------------------------------------------ #
    # Shared execution envelope
    # ------------------------------------------------------------------ #

    async def _execute(self, job_id: uuid.UUID, owner_id: uuid.UUID, handler) -> JobResult:  # type: ignore[no-untyped-def]
        """Claim the job, run `handler`, and record the outcome truthfully."""
        async with self._sessionmaker() as session:
            jobs = IngestionJobRepository(session)
            job = await jobs.get_for_owner(job_id, owner_id)
            if job is None:
                raise JobNotFoundError(f"job {job_id} not found for this owner")

            # Already finished: a duplicate delivery, which brokers do. Return
            # the recorded result rather than redoing the work.
            if job.status is JobStatus.COMPLETED:
                logger.info("job_already_completed", job_id=str(job_id))
                return JobResult(job_id=job_id, status=JobStatus.COMPLETED, detail=dict(job.result))
            if job.status is JobStatus.CANCELLED:
                return JobResult(job_id=job_id, status=JobStatus.CANCELLED, detail={})

            await jobs.mark_processing(job)
            attempt = job.attempts
            await session.commit()

        try:
            detail = await self._run_handler(handler, job_id, owner_id)
        except PermanentJobError as exc:
            await self._record_failure(
                job_id, owner_id, attempt, str(exc), permanent=True, stage="execute"
            )
            return JobResult(job_id=job_id, status=JobStatus.FAILED, detail={}, message=str(exc))
        except Exception as exc:
            # Type name only in the recorded message; the traceback goes to logs.
            message = f"{type(exc).__name__}: {exc}"
            logger.error(
                "job_execution_failed",
                job_id=str(job_id),
                attempt=attempt,
                error_type=type(exc).__name__,
                exc_info=True,
            )
            return await self._record_failure(
                job_id, owner_id, attempt, message, permanent=False, stage="execute"
            )

        async with self._sessionmaker() as session:
            jobs = IngestionJobRepository(session)
            job = await jobs.get_for_owner(job_id, owner_id)
            if job is None:
                raise JobNotFoundError(f"job {job_id} vanished mid-execution")
            await jobs.mark_completed(job, detail)
            await session.commit()

        logger.info("job_completed", job_id=str(job_id), attempt=attempt)
        return JobResult(job_id=job_id, status=JobStatus.COMPLETED, detail=detail)

    async def _run_handler(  # type: ignore[no-untyped-def]
        self, handler, job_id: uuid.UUID, owner_id: uuid.UUID
    ) -> dict[str, object]:
        """Run the handler in its own committed transaction."""
        async with self._sessionmaker() as session:
            try:
                detail = await handler(session, job_id, owner_id)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        return detail

    async def _record_failure(
        self,
        job_id: uuid.UUID,
        owner_id: uuid.UUID,
        attempt: int,
        message: str,
        *,
        permanent: bool,
        stage: str,
    ) -> JobResult:
        """Write the failure in a fresh session, then decide retry vs. terminal."""
        async with self._sessionmaker() as session:
            jobs = IngestionJobRepository(session)
            errors = ProcessingErrorRepository(session)
            job = await jobs.get_for_owner(job_id, owner_id)
            if job is None:
                raise JobNotFoundError(f"job {job_id} vanished during failure handling")

            await errors.record(
                job=job,
                stage=stage,
                error_code="permanent_error" if permanent else "transient_error",
                message=message,
                attempt=max(1, attempt),
            )

            exhausted = permanent or job.attempts >= job.max_attempts
            if exhausted:
                reason = (
                    message
                    if permanent
                    else f"{message} (gave up after {job.attempts} of {job.max_attempts} attempts)"
                )
                await jobs.mark_failed(job, reason)
                await self._mark_document_failed(session, job, reason)
                await session.commit()
                logger.warning(
                    "job_failed_terminal",
                    job_id=str(job_id),
                    permanent=permanent,
                    attempts=job.attempts,
                )
                return JobResult(job_id=job_id, status=JobStatus.FAILED, detail={}, message=reason)

            delay = compute_backoff_seconds(job.attempts, self._settings)
            retry_at = await jobs.schedule_retry(job, message, delay_seconds=delay)
            await session.commit()

        logger.info(
            "job_retry_scheduled",
            job_id=str(job_id),
            attempt=attempt,
            delay_seconds=delay,
            retry_at=retry_at.isoformat(),
        )
        return JobResult(
            job_id=job_id,
            status=JobStatus.RETRY_SCHEDULED,
            detail={"retry_at": retry_at.isoformat(), "delay_seconds": delay},
            retry_scheduled=True,
            message=message,
        )

    @staticmethod
    async def _mark_document_failed(session: AsyncSession, job: IngestionJob, reason: str) -> None:
        """Mirror a terminal job failure onto its document.

        Without this a document sits at `extracting` forever after its job gives
        up, and a user looking at the document has no way to tell it is dead.
        """
        if job.document_id is None:
            return

        documents = DocumentRepository(session)
        document = await documents.get_for_owner(job.document_id, job.owner_id)
        if document is None:
            return
        if document.processing_status in {
            ProcessingStatus.COMPLETED,
            ProcessingStatus.PROVIDER_UNAVAILABLE,
        }:
            # The document finished even though the job's bookkeeping failed.
            # Do not downgrade a genuine success.
            return
        await documents.set_status(document, ProcessingStatus.FAILED, error=reason)

    # ------------------------------------------------------------------ #
    # Handlers
    # ------------------------------------------------------------------ #

    async def _do_document_ingest(
        self, session: AsyncSession, job_id: uuid.UUID, owner_id: uuid.UUID
    ) -> dict[str, object]:
        from app.services.ingestion.pipeline import build_pipeline

        jobs = IngestionJobRepository(session)
        job = await jobs.get_for_owner(job_id, owner_id)
        if job is None or job.document_id is None:
            raise PermanentJobError("job has no document to process")

        pipeline = build_pipeline(session, self._settings)
        outcome: IngestionOutcome = await pipeline.process(job.document_id, owner_id)

        detail = _outcome_detail(outcome)
        version_detail = await self._settle_source_version(
            session, job.document_id, owner_id, outcome
        )
        if version_detail:
            detail.update(version_detail)
        return detail

    async def _settle_source_version(
        self,
        session: AsyncSession,
        document_id: uuid.UUID,
        owner_id: uuid.UUID,
        outcome: IngestionOutcome,
    ) -> dict[str, object]:
        """Promote or fail the source version a document was imported as.

        Only the supplied-document import binds a document to a PENDING
        version (`services/ingestion/importing.py`); an ordinary upload has no
        `source_version_id` and falls straight through. The crawl path settles
        its own version inside `CrawlService`, and its version is no longer
        PENDING by the time anything reaches here, so this cannot double-act.

        Promotion lives here rather than in the request handler because this is
        the first point at which the chunks and embeddings actually exist. An
        import that returned "active" from the API would be claiming success
        from a queued job.
        """
        from app.services.ingestion.versioning import VersioningService

        documents = DocumentRepository(session)
        document = await documents.get_for_owner(document_id, owner_id)
        if document is None or document.source_version_id is None or document.source_id is None:
            return {}

        versions = SourceVersionRepository(session)
        version = await versions.get_for_owner(document.source_version_id, owner_id)
        if version is None or version.status is not VersionStatus.PENDING:
            return {}

        sources = SourceRepository(session)
        source = await sources.get_for_owner(document.source_id, owner_id)
        if source is None:
            return {}

        versioning = VersioningService(session)
        previous_active = await versions.active_for_source(source.id, owner_id)

        # Same refusal as the crawl path: a version that extracted to nothing
        # must not replace one that has content. A reformatted export that
        # breaks extraction looks exactly like a page that became empty, and
        # promoting it would silently blank a fee schedule.
        emptied = (
            outcome.status is ProcessingStatus.COMPLETED
            and outcome.chunks_created == 0
            and previous_active is not None
        )

        if outcome.status is not ProcessingStatus.COMPLETED or emptied:
            reason = (
                "The supplied file produced no indexable text while the current "
                "version has content. Keeping the existing version."
                if emptied
                else outcome.message or f"Processing ended as {outcome.status.value}."
            )
            await versioning.abandon_version(
                version, reason, kept_active=previous_active is not None
            )
            await session.commit()
            return {
                "source_version_status": VersionStatus.FAILED.value,
                "source_version_detail": reason,
            }

        await versioning.promote_version(version, source)
        await session.commit()
        return {
            "source_version_status": VersionStatus.ACTIVE.value,
            "source_version_number": version.version_number,
        }

    async def _do_source_crawl(
        self, session: AsyncSession, job_id: uuid.UUID, owner_id: uuid.UUID
    ) -> dict[str, object]:
        from app.services.ingestion.crawl import CrawlService

        jobs = IngestionJobRepository(session)
        job = await jobs.get_for_owner(job_id, owner_id)
        if job is None or job.source_id is None:
            raise PermanentJobError("job has no source to crawl")

        service = CrawlService(session=session, settings=self._settings)
        result = await service.crawl(job.source_id, owner_id, job_id=job_id)
        return result.as_detail()


def _outcome_detail(outcome: IngestionOutcome) -> dict[str, object]:
    """Flatten a pipeline outcome into the job's stored result.

    Counts are the real ones from the pipeline. A document that produced no
    chunks reports zero rather than being dressed up as a success with content.
    """
    return {
        "document_id": str(outcome.document_id),
        "processing_status": outcome.status.value,
        "chunks_created": outcome.chunks_created,
        "embeddings_created": outcome.embeddings_created,
        "embeddings_reused": outcome.embeddings_reused,
        "warnings": list(outcome.warnings[:20]),
        "message": outcome.message,
    }
