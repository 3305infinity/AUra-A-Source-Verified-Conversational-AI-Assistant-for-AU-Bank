"""Document request/response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from app.db.models import JobStatus, ProcessingStatus
from app.schemas.common import AuraModel


class DocumentRead(AuraModel):
    id: uuid.UUID
    original_filename: str
    title: str | None
    mime_type: str
    file_size: int
    content_hash: str
    version: int
    processing_status: ProcessingStatus
    processing_error: str | None
    source_id: uuid.UUID | None
    source_version_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime

    # `storage_key` is intentionally NOT exposed. It is an internal filesystem
    # locator; publishing it would hand clients a path to reason about and would
    # leak the storage layout.


class DocumentDeleteResponse(AuraModel):
    """Exact deletion outcome.

    Counts are what the database reported, not an optimistic assumption.
    Phase 0 SEC-14 found Cook_GPT reporting `"Deleted N vectors"` after a
    capped query that could silently miss rows.
    """

    document_id: uuid.UUID
    deleted: bool
    chunks_deleted: int
    embeddings_deleted: int
    storage_object_removed: bool


class DocumentUploadResponse(AuraModel):
    document: DocumentRead
    # True when identical bytes already existed for this owner, so a new
    # version row was created rather than a duplicate.
    duplicate_of_existing_content: bool = False
    # Phase 2: the upload stores and enqueues; it does not process. These
    # fields are how a client learns whether processing actually started.
    job_id: uuid.UUID | None = None
    job_status: JobStatus | None = None
    queued: bool = False
    # Set when `queued` is False, explaining why. Never a success message.
    queue_detail: str | None = None
