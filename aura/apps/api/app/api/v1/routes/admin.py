"""Administrative endpoints.

Everything here sits behind `require_admin`, which resolves administrator
status from `settings.admin_subjects` — server configuration, not a database
column. That placement is the point: approval authority the API can write to is
authority an API bug can grant. Becoming an administrator requires editing the
deployment's configuration and restarting it.

Approval is also not sufficient on its own. A source may only be approved if
its URL is on the operator-maintained crawl allowlist, so even a compromised
administrator account cannot cause AUra to fetch a domain the operator never
listed. Two independent controls, one of which is a file on disk.

The import endpoint is here for the same reason. It writes content into an
official source's version history without any fetch, which means the allowlist
— the control that normally decides what may carry that provenance — does not
apply to it. Authority to do that belongs at the same level as authority to
approve, not with the source's owner.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.db.models import ApprovalStatus
from app.dependencies.auth import AdminUser
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.dependencies.jobs import CurrentJobQueue
from app.dependencies.storage import get_storage
from app.repositories.sources import SourceRepository
from app.schemas.common import Page
from app.schemas.source import SourceApprovalUpdate, SourceImportResponse, SourceRead
from app.services.ingestion.importing import (
    DeliveryMethod,
    ImportOutcome,
    SuppliedDocumentImporter,
    SuppliedProvenance,
)
from app.services.ingestion.web.allowlist import get_allowlist
from app.services.ingestion.web.urls import InvalidURLError, canonicalize_url
from app.services.storage import StorageBackend
from app.services.upload_validation import (
    validate_file_content,
    validate_upload_metadata,
)

logger = get_logger(__name__)
router = APIRouter(prefix="/admin", tags=["admin"])

_STREAM_CHUNK = 64 * 1024


@router.get(
    "/sources",
    response_model=Page[SourceRead],
    summary="List sources awaiting review (admin)",
)
async def list_sources_for_review(
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    approval_status: ApprovalStatus = ApprovalStatus.PENDING,
) -> Page[SourceRead]:
    """Sources across all tenants, for review.

    This is the one read in the codebase that deliberately crosses tenants.
    An approval queue that only showed the administrator's own sources would
    be useless, since sources are registered by users.
    """
    repo = SourceRepository(session)
    items = await repo.list_pending_review(
        limit=limit, offset=offset, approval_status=approval_status
    )
    total = await repo.count_pending_review(approval_status=approval_status)
    logger.info(
        "admin_review_queue_listed",
        admin_user_id=str(admin.id),
        approval_status=approval_status.value,
        returned=len(items),
    )
    return Page[SourceRead](
        items=[SourceRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/sources/{source_id}/approval",
    response_model=SourceRead,
    summary="Approve or reject a source (admin)",
)
async def set_source_approval(
    source_id: uuid.UUID,
    payload: SourceApprovalUpdate,
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SourceRead:
    """Record an approval decision for any tenant's source.

    Approving requires the source URL to pass the same allowlist check the
    crawler applies. Reusing `Allowlist.check` rather than re-deriving the rule
    matters: a second implementation would drift, and the drift would be in the
    direction of fetching something nobody approved.

    Rejection has no allowlist requirement — withdrawing permission must never
    be blocked by configuration.
    """
    repo = SourceRepository(session)
    source = await repo.get_any_owner(source_id)
    if source is None:
        raise NotFoundError("Source not found.")

    if payload.approval_status is ApprovalStatus.APPROVED:
        _require_allowlisted(source.canonical_url, settings)

    await repo.set_approval(
        source,
        status=payload.approval_status,
        crawl_enabled=payload.crawl_enabled,
    )
    await session.commit()
    # `updated_at` is set by a server-side onupdate, so after an UPDATE the
    # attribute is stale and reading it would attempt lazy IO outside the async
    # context. Creating a source does not need this: an INSERT returns its
    # server defaults with the flush.
    await session.refresh(source)

    # The owner is identified by id only. An operator note is recorded here and
    # never returned to the owner, who should not learn how they were assessed.
    logger.info(
        "source_approval_set",
        admin_user_id=str(admin.id),
        source_id=str(source.id),
        owner_id=str(source.owner_id),
        approval_status=payload.approval_status.value,
        crawl_enabled=source.crawl_enabled,
        reason=payload.reason,
    )
    return SourceRead.model_validate(source)


@router.post(
    "/sources/{source_id}/import",
    response_model=SourceImportResponse,
    summary="Import an officially supplied document as a source version (admin)",
)
async def import_supplied_document(
    source_id: uuid.UUID,
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    storage: Annotated[StorageBackend, Depends(get_storage)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    queue: CurrentJobQueue,
    file: Annotated[UploadFile, File(description="The supplied PDF, HTML export or data file")],
    supplied_by: Annotated[str, Form(description="Who provided the file, e.g. the bank team")],
    delivery_method: Annotated[DeliveryMethod, Form()] = DeliveryMethod.PDF_PACKAGE,
    supply_reference: Annotated[str | None, Form()] = None,
    retrieved_at: Annotated[datetime | None, Form()] = None,
    effective_date: Annotated[date | None, Form()] = None,
    origin_url: Annotated[str | None, Form()] = None,
) -> SourceImportResponse:
    """Ingest a document the bank supplied directly, as a version of `source_id`.

    This is the authorised alternative to crawling. It performs no network
    request, so no allowlist check applies to the content — but the source
    itself must still be APPROVED and active, which is checked by the same
    `precheck_source` the crawler uses.

    Deduplication is by content, not by filename. Re-importing the same file
    returns `unchanged` and creates nothing, so an operator can safely re-run a
    whole supplied pack without producing duplicate documents or chunks.

    The response reports a *queued* version. Nothing is active until the worker
    has produced chunks and embeddings.
    """
    validated = validate_upload_metadata(
        file.filename or "",
        file.content_type,
        max_document_bytes=settings.max_upload_bytes,
        max_media_bytes=settings.max_media_upload_bytes,
        # HTML exports are accepted here and nowhere else. Crawled HTML has
        # cleared the allowlist and supplied HTML has cleared an administrator;
        # a page uploaded to `POST /documents` by any authenticated user has
        # cleared nothing, so that surface stays as it was.
        allow_import_only=True,
    )

    repo = SourceRepository(session)
    source = await repo.get_any_owner(source_id)
    if source is None:
        raise NotFoundError("Source not found.")

    if origin_url is not None:
        # A stated origin is provenance, so it must be a real, canonical URL
        # rather than free text an operator typed.
        try:
            origin_url = canonicalize_url(origin_url).url
        except InvalidURLError as exc:
            raise ValidationError(f"origin_url is not a usable URL: {exc}") from exc

    provenance = SuppliedProvenance(
        supplied_by=supplied_by.strip(),
        delivery_method=delivery_method,
        # Defaulted, not invented: when the operator does not state when the
        # bank produced the file, the honest fallback is "as of now".
        retrieved_at=retrieved_at or datetime.now(UTC),
        supply_reference=supply_reference,
        effective_date=effective_date,
        origin_url=origin_url,
    )
    if not provenance.supplied_by:
        raise ValidationError("supplied_by is required: a supplied document needs a provider.")

    stored = await storage.write_stream(
        _iter_upload(file), owner_id=source.owner_id, max_bytes=validated.max_bytes
    )

    try:
        if stored.size_bytes == 0:
            raise ValidationError("The supplied file is empty.")

        # Authoritative content check against the bytes on disk. "Official"
        # describes where the file came from, not what is inside it.
        # `local_path` rather than a path from the backend: the validator
        # reads the file's first bytes, and on object storage that means a
        # temporary copy with a defined lifetime.
        with storage.local_path(stored.storage_key) as stored_path:
            validate_file_content(stored_path, validated.family)

        importer = SuppliedDocumentImporter(session=session, settings=settings, storage=storage)
        result = await importer.import_document(
            source,
            stored=stored,
            validated=validated,
            provenance=provenance,
            queue=queue,
        )
    except BaseException:
        # Safe to delete only because nothing reaching here can have committed
        # a row that points at this blob. `import_document` commits exactly
        # once, inside `submit_document_ingest`, and that call cannot raise:
        # both queue backends convert a broker failure into an
        # `EnqueueOutcome`, which is the whole reason a dispatch failure does
        # not lose an upload. If a queue backend is ever changed to raise,
        # this becomes a committed document pointing at a deleted file — split
        # the try in two at that point.
        storage.delete(stored.storage_key)
        raise

    if not result.stored_blob_is_wanted:
        # No document row points at this blob, so leaving it would be a leak.
        storage.delete(stored.storage_key)

    logger.info(
        "source_document_imported",
        admin_user_id=str(admin.id),
        source_id=str(source.id),
        owner_id=str(source.owner_id),
        outcome=result.outcome.value,
        delivery_method=delivery_method.value,
        version_number=result.version_number,
        queued=result.queued,
    )

    # Both are errors, and both are raised rather than returned with a 200 and
    # an `outcome` field. A script importing a pack of files should not have to
    # read the body to notice that one of them was rejected.
    if result.outcome is ImportOutcome.REFUSED:
        raise ConflictError(result.message)
    if result.outcome is ImportOutcome.UNUSABLE:
        raise ValidationError(result.message)

    return SourceImportResponse(
        source_id=result.source_id,
        outcome=result.outcome,
        message=result.message,
        version_number=result.version_number,
        version_id=result.version_id,
        document_id=result.document_id,
        content_hash=result.content_hash,
        job_id=result.job_id,
        queued=result.queued,
        queue_detail=result.queue_detail,
        effective_date=(
            date.fromisoformat(value) if (value := result.metadata.get("effective_date")) else None
        ),
        replaces_version=result.metadata.get("replaces_version"),
    )


async def _iter_upload(upload: UploadFile) -> AsyncIterator[bytes]:
    """Yield the upload in bounded blocks so nothing is fully buffered."""
    while True:
        block = await upload.read(_STREAM_CHUNK)
        if not block:
            break
        yield block


def _require_allowlisted(canonical_url: str | None, settings: Settings) -> None:
    """Refuse approval for a URL the operator has not allowlisted."""
    if not canonical_url:
        raise ConflictError(
            "Source has no canonical URL, so there is nothing to approve for crawling."
        )

    try:
        canonical = canonicalize_url(canonical_url)
    except InvalidURLError as exc:
        raise ConflictError(f"Source URL cannot be approved: {exc}") from exc

    decision = get_allowlist(settings.crawl_allowlist_path).check(canonical.url)
    if not decision.allowed:
        raise ConflictError(
            "Source URL is not on the crawl allowlist, so it cannot be "
            f"approved. {decision.reason.rstrip('.')}."
        )
