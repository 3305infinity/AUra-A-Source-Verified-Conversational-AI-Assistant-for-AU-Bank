"""Ingestion job schemas.

`queued` is reported separately from `status` on purpose. A client needs to
distinguish "accepted and will be processed" from "accepted and recorded, but
dispatch failed" — Step 2 forbids reporting the second as success, and a single
boolean buried in an enum is easy to miss.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import Field

from app.db.models import JobStatus, JobType, ProcessingStatus
from app.schemas.common import AuraModel


class JobRead(AuraModel):
    id: uuid.UUID
    job_type: JobType
    status: JobStatus
    document_id: uuid.UUID | None
    source_id: uuid.UUID | None
    attempts: int
    max_attempts: int
    # Operator-facing summary of the latest failure. Never document content.
    last_error: str | None
    next_retry_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime

    # `broker_task_id` and `idempotency_key` are intentionally NOT exposed.
    # The first is internal infrastructure detail; the second is a key a client
    # could use to probe for another tenant's jobs if it ever leaked.


class ProcessingErrorRead(AuraModel):
    stage: str
    error_code: str
    message: str
    attempt: int
    occurred_at: datetime


class JobSubmissionResponse(AuraModel):
    """Returned whenever work is submitted."""

    job_id: uuid.UUID
    status: JobStatus
    #: True only when the broker accepted the message.
    queued: bool
    #: Present when `queued` is False — why dispatch did not happen.
    detail: str | None = None


class DocumentStatusResponse(AuraModel):
    """Combined document + job state.

    Both are reported because they can legitimately disagree: a document can sit
    at `pending` while its job is `queue_failed`, and the user needs to see that
    the reason nothing is happening is the queue, not the file.
    """

    document_id: uuid.UUID
    #: The document's own version number, incremented when content is replaced.
    document_version: int
    #: Set when the document was produced by crawling a source.
    source_id: uuid.UUID | None
    source_version_id: uuid.UUID | None

    processing_status: ProcessingStatus
    processing_error: str | None

    chunk_count: int
    #: Vectors that actually exist. Chunks are not retrievable without these.
    embedding_count: int
    #: True only when the document completed AND has at least one vector.
    #:
    #: `processing_status == completed` alone is not enough to answer "can this
    #: be found?". A document whose text extracted to nothing completes with
    #: zero chunks and zero vectors, which is a correct outcome but not an
    #: indexed one. Reporting that as indexed is what Task 3 forbids, so the
    #: flag is computed from the rows rather than from the status enum.
    indexed: bool

    created_at: datetime
    updated_at: datetime

    job: JobRead | None
    recent_errors: list[ProcessingErrorRead] = Field(default_factory=list)
    is_terminal: bool
