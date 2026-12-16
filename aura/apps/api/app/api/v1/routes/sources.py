"""Source endpoints.

Every handler takes `CurrentUser` and passes `user.id` to a repository method
that applies it as a WHERE predicate. No handler reads an owner from the
request. That is the Phase 0 SEC-03 fix, enforced at the query layer as Step 5
requires.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.db.models import ApprovalStatus, JobStatus, Source
from app.dependencies.auth import CurrentUser
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.dependencies.jobs import CurrentJobQueue
from app.repositories.jobs import IngestionJobRepository
from app.repositories.source_versions import SourceVersionRepository
from app.repositories.sources import SourceRepository
from app.schemas.common import Page
from app.schemas.job import JobRead, JobSubmissionResponse
from app.schemas.source import SourceCreate, SourceRead, SourceVersionRead
from app.services.ingestion.jobs.submission import submit_source_crawl

logger = get_logger(__name__)
router = APIRouter(prefix="/sources", tags=["sources"])


@router.post(
    "",
    response_model=SourceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a source",
)
async def create_source(
    payload: SourceCreate,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SourceRead:
    """Create a source owned by the authenticated user.

    Always created PENDING. A client cannot set `approval_status`; the schema
    has no such field and forbids extras.
    """
    repo = SourceRepository(session)

    if payload.canonical_url:
        existing = await repo.find_by_url(user.id, payload.canonical_url)
        if existing is not None:
            raise ConflictError(
                "A source with this URL is already registered.",
                log_context={"source_id": str(existing.id)},
            )

    source = await repo.create(
        owner_id=user.id,
        title=payload.title,
        source_type=payload.source_type,
        canonical_url=payload.canonical_url,
        approval_status=ApprovalStatus.PENDING,
    )
    await session.commit()
    logger.info("source_created", source_id=str(source.id))
    return SourceRead.model_validate(source)


@router.get("", response_model=Page[SourceRead], summary="List sources")
async def list_sources(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    approval_status: ApprovalStatus | None = None,
) -> Page[SourceRead]:
    """List the authenticated user's sources. Never another tenant's."""
    repo = SourceRepository(session)
    items = await repo.list_for_owner(
        user.id, limit=limit, offset=offset, approval_status=approval_status
    )
    total = await repo.count_for_owner(user.id, approval_status=approval_status)
    return Page[SourceRead](
        items=[SourceRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{source_id}", response_model=SourceRead, summary="Get a source")
async def get_source(
    source_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SourceRead:
    """Fetch one source.

    A source owned by another tenant produces the same 404 as one that does not
    exist — existence must not leak across tenants (Step 5).
    """
    repo = SourceRepository(session)
    source = await repo.get_for_owner(source_id, user.id)
    if source is None:
        raise NotFoundError("Source not found.")
    return SourceRead.model_validate(source)


async def _owned_source(session: AsyncSession, source_id: uuid.UUID, owner_id: uuid.UUID) -> Source:
    """Load a source or raise the same 404 a missing one produces.

    Shared by the sub-resource handlers below so none of them can accidentally
    skip the ownership predicate.
    """
    source = await SourceRepository(session).get_for_owner(source_id, owner_id)
    if source is None:
        raise NotFoundError("Source not found.")
    return source


@router.post(
    "/{source_id}/crawl",
    response_model=JobSubmissionResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request a crawl of a source",
)
async def crawl_source(
    source_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    queue: CurrentJobQueue,
) -> JobSubmissionResponse:
    """Queue a crawl. Returns 202: the fetch happens on a worker, not here.

    Approval is checked before a job row is written. Queueing work that
    `CrawlService` will certainly refuse would burn an attempt and leave a
    failed job for the owner to puzzle over, so the refusal is immediate and
    names the reason.

    The owner cannot approve their own source — that is the admin router. All
    this endpoint can do for an unapproved source is explain why not.
    """
    source = await _owned_source(session, source_id, user.id)

    if source.approval_status is not ApprovalStatus.APPROVED:
        raise ConflictError(
            f"Source approval status is '{source.approval_status.value}'. "
            "Only approved sources can be crawled.",
            log_context={"source_id": str(source.id)},
        )
    if not source.is_active:
        raise ConflictError("Source is not active.", log_context={"source_id": str(source.id)})
    if not source.canonical_url:
        raise ConflictError(
            "Source has no canonical URL to fetch.",
            log_context={"source_id": str(source.id)},
        )

    submission = await submit_source_crawl(
        session=session,
        queue=queue,
        settings=settings,
        source=source,
        owner_id=user.id,
    )
    await session.commit()
    logger.info(
        "source_crawl_requested",
        source_id=str(source.id),
        job_id=str(submission.job.id),
        queued=submission.queued,
    )
    return JobSubmissionResponse(
        job_id=submission.job.id,
        status=submission.status,
        queued=submission.queued,
        detail=submission.outcome.reason,
    )


@router.get(
    "/{source_id}/versions",
    response_model=Page[SourceVersionRead],
    summary="List versions of a source",
)
async def list_source_versions(
    source_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> Page[SourceVersionRead]:
    """Version history, newest first.

    Every version is listed, not only the ACTIVE one: a SUPERSEDED or FAILED
    row is the record of what was tried, and hiding it would make a failed
    refresh look like it never happened.
    """
    await _owned_source(session, source_id, user.id)
    repo = SourceVersionRepository(session)
    items = await repo.list_for_source(source_id, user.id, limit=limit, offset=offset)
    total = await repo.count_for_source(source_id, user.id)
    return Page[SourceVersionRead](
        items=[SourceVersionRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{source_id}/jobs",
    response_model=Page[JobRead],
    summary="List ingestion jobs for a source",
)
async def list_source_jobs(
    source_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    job_status: JobStatus | None = None,
) -> Page[JobRead]:
    """Crawl jobs for this source, newest first."""
    await _owned_source(session, source_id, user.id)
    repo = IngestionJobRepository(session)
    items = await repo.list_for_owner(
        user.id, limit=limit, offset=offset, status=job_status, source_id=source_id
    )
    total = await repo.count_for_owner(user.id, status=job_status, source_id=source_id)
    return Page[JobRead](
        items=[JobRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
