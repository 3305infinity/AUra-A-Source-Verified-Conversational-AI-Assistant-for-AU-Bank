"""Document endpoints: upload, list, read, delete.

Upload lifecycle (and why it is ordered this way):

1. Validate filename + declared MIME. Cheap, rejects before any write.
2. Stream to a temp file, enforcing the size cap *during* the write.
3. Verify magic bytes on the stored file. Authoritative — this is what blocks
   `evil.exe.pdf` (Phase 0 SEC-04).
4. Insert the database row.
5. Commit.
6. Only on failure, remove the blob.

The blob is written before the row deliberately: a committed row pointing at a
missing file is a corrupt catalogue, whereas an orphaned blob is reclaimable
garbage. We fail toward the recoverable state. Cook_GPT did the reverse and
leaked a file on every failed ingest (SEC-15).

Deletion removes the row first and the blob only after commit. A blob deleted
before a rolled-back transaction would leave a row pointing at nothing.

Phase 2: the upload handler stores, records and **enqueues**. It does not parse,
transcribe or embed — Step 2 forbids doing that inside a request handler, and a
60-minute video would otherwise hold a worker for an hour. The response carries
a job identifier and a pending status, and says plainly when dispatch failed.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.db.models import ProcessingStatus
from app.dependencies.auth import CurrentUser
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.dependencies.jobs import CurrentJobQueue
from app.dependencies.storage import get_storage
from app.repositories.documents import ChunkRepository, DocumentRepository, EmbeddingRepository
from app.repositories.jobs import IngestionJobRepository, ProcessingErrorRepository
from app.repositories.sources import SourceRepository
from app.schemas.common import Page
from app.schemas.document import (
    DocumentDeleteResponse,
    DocumentRead,
    DocumentUploadResponse,
)
from app.schemas.job import (
    DocumentStatusResponse,
    JobRead,
    JobSubmissionResponse,
    ProcessingErrorRead,
)
from app.services.ingestion.jobs.submission import submit_document_ingest
from app.services.storage import StorageBackend
from app.services.upload_validation import (
    validate_file_content,
    validate_upload_metadata,
)

logger = get_logger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])

_STREAM_CHUNK = 64 * 1024


async def _iter_upload(upload: UploadFile) -> AsyncIterator[bytes]:
    """Yield the upload in bounded blocks so nothing is fully buffered."""
    while True:
        block = await upload.read(_STREAM_CHUNK)
        if not block:
            break
        yield block


@router.post(
    "",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a document",
)
async def upload_document(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    storage: Annotated[StorageBackend, Depends(get_storage)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    queue: CurrentJobQueue,
    file: Annotated[UploadFile, File(description="The document to ingest")],
    source_id: Annotated[uuid.UUID | None, Form()] = None,
) -> DocumentUploadResponse:
    """Upload, store and enqueue a document.

    There is no `owner_id` form field. Ownership is the authenticated user, and
    a client cannot express anything else.

    Returns 201 with `processing_status: pending`. Processing happens in a
    worker; poll `GET /documents/{id}/status` for progress.
    """
    validated = validate_upload_metadata(
        file.filename or "",
        file.content_type,
        max_document_bytes=settings.max_upload_bytes,
        max_media_bytes=settings.max_media_upload_bytes,
    )

    # A source, if given, must belong to the caller. Checking here prevents a
    # client attaching its document to another tenant's source.
    if source_id is not None:
        source = await SourceRepository(session).get_for_owner(source_id, user.id)
        if source is None:
            raise NotFoundError("Source not found.")

    stored = await storage.write_stream(
        _iter_upload(file), owner_id=user.id, max_bytes=validated.max_bytes
    )

    try:
        if stored.size_bytes == 0:
            raise ValidationError("The uploaded file is empty.")

        # Authoritative content check, against the bytes actually on disk.
        # `local_path` rather than a path from the backend: the validator
        # reads the file's first bytes, and on object storage that means a
        # temporary copy with a defined lifetime.
        with storage.local_path(stored.storage_key) as stored_path:
            validate_file_content(stored_path, validated.family)

        repo = DocumentRepository(session)
        duplicate = await repo.find_duplicate(user.id, stored.sha256)
        version = await repo.next_version(user.id, stored.sha256) if duplicate else 1

        document = await repo.create(
            owner_id=user.id,
            original_filename=validated.original_filename,
            storage_key=stored.storage_key,
            mime_type=validated.effective_mime,
            file_size=stored.size_bytes,
            content_hash=stored.sha256,
            version=version,
            source_id=source_id,
            processing_status=ProcessingStatus.PENDING,
        )
        await session.commit()
    except BaseException:
        # Never leave a blob behind for a row that was not committed.
        storage.delete(stored.storage_key)
        raise

    logger.info(
        "document_uploaded",
        document_id=str(document.id),
        size_bytes=stored.size_bytes,
        family=validated.family.value,
    )

    # Enqueue only after the document row is committed. The blob and the row
    # are durable by this point, so a dispatch failure costs us a queued job,
    # never the upload itself.
    submission = await submit_document_ingest(
        session=session,
        queue=queue,
        settings=settings,
        document=document,
        owner_id=user.id,
    )

    return DocumentUploadResponse(
        document=DocumentRead.model_validate(document),
        duplicate_of_existing_content=duplicate is not None,
        job_id=submission.job.id,
        job_status=submission.job.status,
        queued=submission.queued,
        # Only populated on failure. A successful enqueue says nothing extra.
        queue_detail=None if submission.queued else submission.outcome.reason,
    )


@router.get("", response_model=Page[DocumentRead], summary="List documents")
async def list_documents(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    processing_status: ProcessingStatus | None = None,
) -> Page[DocumentRead]:
    repo = DocumentRepository(session)
    items = await repo.list_for_owner(user.id, limit=limit, offset=offset, status=processing_status)
    total = await repo.count_for_owner(user.id, status=processing_status)
    return Page[DocumentRead](
        items=[DocumentRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{document_id}", response_model=DocumentRead, summary="Get a document")
async def get_document(
    document_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DocumentRead:
    """Fetch one document. Another tenant's document yields 404, not 403."""
    document = await DocumentRepository(session).get_for_owner(document_id, user.id)
    if document is None:
        raise NotFoundError("Document not found.")
    return DocumentRead.model_validate(document)


@router.get(
    "/{document_id}/status",
    response_model=DocumentStatusResponse,
    summary="Get processing status",
)
async def get_document_status(
    document_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DocumentStatusResponse:
    """Processing state for one document.

    Reports the document status, its job, and the recent error history. A
    document stuck at `pending` with a `queue_failed` job is a queue problem,
    not a file problem, and this endpoint is what makes that visible instead of
    leaving a user to guess.
    """
    document = await DocumentRepository(session).get_for_owner(document_id, user.id)
    if document is None:
        raise NotFoundError("Document not found.")

    jobs = IngestionJobRepository(session)
    job = await jobs.latest_for_document(document_id, user.id)
    errors = (
        await ProcessingErrorRepository(session).list_for_job(job.id, user.id, limit=5)
        if job is not None
        else []
    )
    chunk_count = await ChunkRepository(session).count_for_document(document_id, user.id)
    embedding_count = await EmbeddingRepository(session).count_for_document(document_id, user.id)

    return DocumentStatusResponse(
        document_id=document.id,
        document_version=document.version,
        source_id=document.source_id,
        source_version_id=document.source_version_id,
        processing_status=document.processing_status,
        processing_error=document.processing_error,
        chunk_count=chunk_count,
        embedding_count=embedding_count,
        # Both conditions, deliberately. Completion says the pipeline finished;
        # a vector count says there is something to retrieve.
        indexed=document.processing_status is ProcessingStatus.COMPLETED and embedding_count > 0,
        created_at=document.created_at,
        updated_at=document.updated_at,
        job=JobRead.model_validate(job) if job is not None else None,
        recent_errors=[ProcessingErrorRead.model_validate(e) for e in errors],
        is_terminal=document.processing_status
        in {
            ProcessingStatus.COMPLETED,
            ProcessingStatus.FAILED,
            ProcessingStatus.PROVIDER_UNAVAILABLE,
        },
    )


@router.post(
    "/{document_id}/retry",
    response_model=JobSubmissionResponse,
    summary="Retry processing",
)
async def retry_document(
    document_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    queue: CurrentJobQueue,
) -> JobSubmissionResponse:
    """Resubmit a failed document for processing.

    Reuses the document's existing job rather than creating a second one, so
    `attempts` stays a true count. `attempts` is deliberately **not** reset: a
    manual retry is another attempt, and zeroing the counter would let a
    permanently broken file be retried forever while still looking healthy.

    A job that is already running, or has already succeeded, is a 409 — silently
    starting a duplicate would double-process the document.
    """
    document = await DocumentRepository(session).get_for_owner(document_id, user.id)
    if document is None:
        raise NotFoundError("Document not found.")

    jobs = IngestionJobRepository(session)
    job = await jobs.latest_for_document(document_id, user.id)

    if job is not None:
        if jobs.is_active(job):
            raise ConflictError(
                "This document is already queued or being processed.",
                log_context={"job_id": str(job.id), "job_status": job.status.value},
            )
        if not jobs.is_retryable(job):
            raise ConflictError(
                f"A job in state '{job.status.value}' cannot be retried.",
                log_context={"job_id": str(job.id)},
            )
        if job.attempts >= job.max_attempts:
            # Raising the ceiling is an operator decision, not something a
            # client should be able to do by pressing a button repeatedly.
            raise ConflictError(
                f"This document has used all {job.max_attempts} processing "
                "attempts. Raise the attempt limit or re-upload it.",
                log_context={"job_id": str(job.id), "attempts": job.attempts},
            )
        await jobs.reset_for_retry(job)
        await session.commit()

    await DocumentRepository(session).set_status(document, ProcessingStatus.PENDING, error=None)
    await session.commit()

    submission = await submit_document_ingest(
        session=session,
        queue=queue,
        settings=settings,
        document=document,
        owner_id=user.id,
    )
    logger.info(
        "document_retry_submitted",
        document_id=str(document_id),
        job_id=str(submission.job.id),
        queued=submission.queued,
    )
    return JobSubmissionResponse(
        job_id=submission.job.id,
        status=submission.job.status,
        queued=submission.queued,
        detail=None if submission.queued else submission.outcome.reason,
    )


@router.delete(
    "/{document_id}",
    response_model=DocumentDeleteResponse,
    summary="Delete a document",
)
async def delete_document(
    document_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    storage: Annotated[StorageBackend, Depends(get_storage)],
) -> DocumentDeleteResponse:
    """Delete one document and everything derived from it.

    Explicit single-resource deletion only — there is no bulk or implicit
    whole-collection delete anywhere in this API (Phase 0 SEC-05, where
    omitting a filename destroyed an entire collection).

    The response carries exact counts from the database. Nothing is reported as
    deleted unless it was (SEC-14).
    """
    repo = DocumentRepository(session)
    result = await repo.delete_for_owner(document_id, user.id)

    if not result.document_deleted:
        # Absent, or owned by someone else — indistinguishable by design.
        raise NotFoundError("Document not found.")

    # Commit before touching the blob: if the transaction rolls back, the file
    # must still be there.
    await session.commit()

    storage_removed = storage.delete(result.storage_key) if result.storage_key else False
    if result.storage_key and not storage_removed:
        # The catalogue is correct; the blob is orphaned. Surfaced truthfully in
        # the response rather than being smoothed over.
        logger.warning("document_blob_not_removed", document_id=str(document_id))

    return DocumentDeleteResponse(
        document_id=document_id,
        deleted=True,
        chunks_deleted=result.chunks_deleted,
        embeddings_deleted=result.embeddings_deleted,
        storage_object_removed=storage_removed,
    )
