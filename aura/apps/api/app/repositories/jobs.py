"""Ingestion job and processing-error repositories.

Every method is owner-scoped, like the Phase 1 repositories. A job is a
tenant-owned resource: one tenant must not be able to read, retry or cancel
another's work, and the only way to guarantee that is to make an un-scoped
accessor impossible to reach for.

Idempotency
-----------
`get_or_create` keys on `(owner_id, idempotency_key)` with a database unique
constraint, and handles the lost race by re-reading rather than by locking. Two
concurrent submissions of the same key therefore produce one job and two
identical responses, which is what a client retrying a timed-out request needs.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models import (
    ACTIVE_JOB_STATUSES,
    RETRYABLE_JOB_STATUSES,
    IngestionJob,
    JobStatus,
    JobType,
    ProcessingError,
)

logger = get_logger(__name__)

#: Message/field length caps. These columns are operator-facing diagnostics,
#: not a place for payload text to accumulate.
_MAX_ERROR_CHARS = 2000


@dataclass(frozen=True, slots=True)
class JobCreation:
    job: IngestionJob
    created: bool


class IngestionJobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- reads ------------------------------------------------------------

    async def get_for_owner(self, job_id: uuid.UUID, owner_id: uuid.UUID) -> IngestionJob | None:
        stmt = select(IngestionJob).where(
            IngestionJob.id == job_id, IngestionJob.owner_id == owner_id
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_idempotency_key(self, owner_id: uuid.UUID, key: str) -> IngestionJob | None:
        stmt = select(IngestionJob).where(
            IngestionJob.owner_id == owner_id, IngestionJob.idempotency_key == key
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        status: JobStatus | None = None,
        job_type: JobType | None = None,
        document_id: uuid.UUID | None = None,
        source_id: uuid.UUID | None = None,
    ) -> Sequence[IngestionJob]:
        stmt = select(IngestionJob).where(IngestionJob.owner_id == owner_id)
        if status is not None:
            stmt = stmt.where(IngestionJob.status == status)
        if job_type is not None:
            stmt = stmt.where(IngestionJob.job_type == job_type)
        if document_id is not None:
            stmt = stmt.where(IngestionJob.document_id == document_id)
        if source_id is not None:
            stmt = stmt.where(IngestionJob.source_id == source_id)
        stmt = stmt.order_by(IngestionJob.created_at.desc()).limit(limit).offset(offset)
        return (await self._session.execute(stmt)).scalars().all()

    async def count_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        status: JobStatus | None = None,
        source_id: uuid.UUID | None = None,
    ) -> int:
        stmt = select(func.count(IngestionJob.id)).where(IngestionJob.owner_id == owner_id)
        if status is not None:
            stmt = stmt.where(IngestionJob.status == status)
        if source_id is not None:
            stmt = stmt.where(IngestionJob.source_id == source_id)
        return int((await self._session.execute(stmt)).scalar_one())

    async def latest_for_document(
        self, document_id: uuid.UUID, owner_id: uuid.UUID
    ) -> IngestionJob | None:
        stmt = (
            select(IngestionJob)
            .where(IngestionJob.document_id == document_id, IngestionJob.owner_id == owner_id)
            .order_by(IngestionJob.created_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def count_by_status(self, owner_id: uuid.UUID) -> dict[JobStatus, int]:
        """One grouped query rather than one query per status."""
        stmt = (
            select(IngestionJob.status, func.count(IngestionJob.id))
            .where(IngestionJob.owner_id == owner_id)
            .group_by(IngestionJob.status)
        )
        rows = (await self._session.execute(stmt)).all()
        return {status: int(count) for status, count in rows}

    # -- writes -----------------------------------------------------------

    async def get_or_create(
        self,
        *,
        owner_id: uuid.UUID,
        job_type: JobType,
        idempotency_key: str,
        document_id: uuid.UUID | None = None,
        source_id: uuid.UUID | None = None,
        max_attempts: int = 3,
    ) -> JobCreation:
        """Return the existing job for this key, or create one.

        The SAVEPOINT is what makes the race-loss recoverable: without it an
        IntegrityError would poison the outer transaction and the caller's whole
        request would have to be abandoned.
        """
        existing = await self.get_by_idempotency_key(owner_id, idempotency_key)
        if existing is not None:
            return JobCreation(job=existing, created=False)

        job = IngestionJob(
            owner_id=owner_id,
            job_type=job_type,
            status=JobStatus.PENDING,
            document_id=document_id,
            source_id=source_id,
            idempotency_key=idempotency_key,
            max_attempts=max_attempts,
        )
        try:
            async with self._session.begin_nested():
                self._session.add(job)
                await self._session.flush()
        except IntegrityError:
            # Lost the race. The winner's row is the answer.
            concurrent = await self.get_by_idempotency_key(owner_id, idempotency_key)
            if concurrent is None:
                raise
            return JobCreation(job=concurrent, created=False)

        return JobCreation(job=job, created=True)

    async def mark_queued(self, job: IngestionJob, broker_task_id: str | None) -> None:
        job.status = JobStatus.QUEUED
        job.broker_task_id = broker_task_id
        job.last_error = None
        await self._session.flush()

    async def mark_queue_failed(self, job: IngestionJob, reason: str) -> None:
        """Record that dispatch failed but the work is intact.

        Not `FAILED`: nothing is wrong with the document. An operator (or the
        retry endpoint) can resubmit once the broker is back.
        """
        job.status = JobStatus.QUEUE_FAILED
        job.last_error = reason[:_MAX_ERROR_CHARS]
        await self._session.flush()

    async def mark_processing(self, job: IngestionJob) -> None:
        job.status = JobStatus.PROCESSING
        job.attempts += 1
        job.started_at = datetime.now(UTC)
        job.next_retry_at = None
        await self._session.flush()

    async def mark_completed(self, job: IngestionJob, result: dict[str, object]) -> None:
        job.status = JobStatus.COMPLETED
        job.result = result
        job.last_error = None
        job.finished_at = datetime.now(UTC)
        job.next_retry_at = None
        await self._session.flush()

    async def mark_failed(self, job: IngestionJob, reason: str) -> None:
        """Terminal failure — attempts are exhausted or the error is permanent."""
        job.status = JobStatus.FAILED
        job.last_error = reason[:_MAX_ERROR_CHARS]
        job.finished_at = datetime.now(UTC)
        job.next_retry_at = None
        await self._session.flush()

    async def schedule_retry(
        self, job: IngestionJob, reason: str, *, delay_seconds: int
    ) -> datetime:
        job.status = JobStatus.RETRY_SCHEDULED
        job.last_error = reason[:_MAX_ERROR_CHARS]
        retry_at = datetime.now(UTC) + timedelta(seconds=delay_seconds)
        job.next_retry_at = retry_at
        await self._session.flush()
        return retry_at

    async def reset_for_retry(self, job: IngestionJob) -> None:
        """Prepare a job for manual resubmission.

        `attempts` is deliberately NOT reset. A manual retry is another attempt,
        and zeroing the counter would let a permanently broken document be
        retried forever while still looking healthy.
        """
        job.status = JobStatus.PENDING
        job.finished_at = None
        job.next_retry_at = None
        await self._session.flush()

    async def due_retries(self, *, limit: int = 100) -> Sequence[IngestionJob]:
        """Jobs whose retry time has arrived. Cross-tenant by design.

        This is the only un-scoped query in the repository layer, and it exists
        solely for the scheduler, which has no tenant context. It returns rows
        for dispatch, never for display, and the work it dispatches is executed
        under each job's own `owner_id`.
        """
        now = datetime.now(UTC)
        stmt = (
            select(IngestionJob)
            .where(
                IngestionJob.status == JobStatus.RETRY_SCHEDULED,
                IngestionJob.next_retry_at.is_not(None),
                IngestionJob.next_retry_at <= now,
            )
            .order_by(IngestionJob.next_retry_at)
            .limit(limit)
        )
        return (await self._session.execute(stmt)).scalars().all()

    @staticmethod
    def is_retryable(job: IngestionJob) -> bool:
        return job.status in RETRYABLE_JOB_STATUSES

    @staticmethod
    def is_active(job: IngestionJob) -> bool:
        return job.status in ACTIVE_JOB_STATUSES


class ProcessingErrorRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        *,
        job: IngestionJob,
        stage: str,
        error_code: str,
        message: str,
        attempt: int | None = None,
    ) -> ProcessingError:
        error = ProcessingError(
            job_id=job.id,
            owner_id=job.owner_id,
            stage=stage[:32],
            error_code=error_code[:64],
            message=message[:_MAX_ERROR_CHARS],
            # `attempt` must be >= 1 (CHECK); a failure before the first attempt
            # was counted is still attempt 1.
            attempt=attempt if attempt is not None else max(1, job.attempts),
        )
        self._session.add(error)
        await self._session.flush()
        return error

    async def list_for_job(
        self, job_id: uuid.UUID, owner_id: uuid.UUID, *, limit: int = 50
    ) -> Sequence[ProcessingError]:
        stmt = (
            select(ProcessingError)
            .where(ProcessingError.job_id == job_id, ProcessingError.owner_id == owner_id)
            .order_by(ProcessingError.occurred_at.desc())
            .limit(limit)
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def count_for_owner(self, owner_id: uuid.UUID) -> int:
        stmt = select(func.count(ProcessingError.id)).where(ProcessingError.owner_id == owner_id)
        return int((await self._session.execute(stmt)).scalar_one())
