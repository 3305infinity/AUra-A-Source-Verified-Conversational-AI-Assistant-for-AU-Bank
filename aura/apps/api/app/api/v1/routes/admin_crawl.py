"""Crawl control plane: inventory, refresh runs, change history.

Everything here sits behind `require_admin`, the same dependency the approval
endpoints use. Administrator status is resolved from `settings.admin_subjects`
— server configuration, not a database column and not a hardcoded identity —
so becoming an administrator means editing the deployment and restarting it.

Tenancy
-------
Unlike the approval queue, these reads are **tenant-scoped**: an administrator
sees their own corpus, because `owner_id` comes from their verified token and
every repository call takes it. That is deliberate. The approval queue has to
cross tenants to be useful; an inventory does not, and a cross-tenant inventory
would be a way to enumerate another tenant's sources.

Why triggering is asynchronous
------------------------------
A refresh is hundreds of paced fetches. It is dispatched to a worker and the
endpoint returns immediately with what it knows. The endpoint never reports a
refresh as started when the broker refused the message — "dispatched: false"
with the reason is the honest answer, and the operator can see no run appeared.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.core.logging import get_logger
from app.db.models import (
    ApprovalStatus,
    RefreshTrigger,
    Source,
    UrlContentKind,
    UrlInclusion,
    VersionStatus,
)
from app.dependencies.auth import AdminUser
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.repositories.inventory import (
    ChangeRepository,
    DiscoveredUrlRepository,
    RefreshRunRepository,
)
from app.schemas.common import Page
from app.schemas.crawl import (
    ContentChangeRead,
    CorpusOverview,
    DiscoveredUrlRead,
    RefreshAccepted,
    RefreshRequest,
    RefreshRunRead,
    RetryRequest,
    RetryResult,
)
from app.services.ingestion.jobs.refresh_dispatch import dispatch_refresh

logger = get_logger(__name__)
router = APIRouter(prefix="/admin/crawl", tags=["admin"])


# --------------------------------------------------------------------------- #
# Overview
# --------------------------------------------------------------------------- #


@router.get(
    "/overview",
    response_model=CorpusOverview,
    summary="Corpus and crawl status (admin)",
)
async def corpus_overview(
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> CorpusOverview:
    """Everything the dashboard shows, read live from the database."""
    owner_id = admin.id
    inventory = DiscoveredUrlRepository(session)
    runs = RefreshRunRepository(session)

    inclusion_counts = await inventory.counts_by_inclusion(owner_id)
    last_success = await runs.last_successful(owner_id)
    running = await runs.active_run(owner_id)

    interval = timedelta(hours=settings.crawl_default_frequency_hours)
    # Null when nothing has succeeded yet: the next refresh is "as soon as the
    # scheduler notices", and inventing a time would be a guess.
    next_refresh = (
        last_success.finished_at + interval
        if last_success is not None and last_success.finished_at is not None
        else None
    )

    approved_sources = await session.scalar(
        select(func.count())
        .select_from(Source)
        .where(Source.owner_id == owner_id, Source.approval_status == ApprovalStatus.APPROVED)
    )
    indexed_documents = await _count_active_versions(session, owner_id)

    stale_cutoff = datetime.now(UTC) - interval
    stale_sources = await session.scalar(
        select(func.count())
        .select_from(Source)
        .where(
            Source.owner_id == owner_id,
            Source.approval_status == ApprovalStatus.APPROVED,
            Source.is_active.is_(True),
            # Never crawled counts as stale: it is the most stale a source can be.
            (Source.last_successful_crawl_at.is_(None))
            | (Source.last_successful_crawl_at < stale_cutoff),
        )
    )

    return CorpusOverview(
        discovered=sum(inclusion_counts.values()),
        relevant=inclusion_counts.get(UrlInclusion.INCLUDED, 0),
        excluded=inclusion_counts.get(UrlInclusion.EXCLUDED, 0),
        pending=inclusion_counts.get(UrlInclusion.PENDING, 0),
        approved_sources=int(approved_sources or 0),
        awaiting_approval=await inventory.count_awaiting_approval(owner_id),
        crawled=await inventory.count_crawled(owner_id),
        indexed_documents=indexed_documents,
        pdfs_discovered=await inventory.count_for_owner(owner_id, content_kind=UrlContentKind.PDF),
        pdfs_indexed=await _count_indexed_pdfs(session, owner_id),
        failed=await inventory.count_for_owner(owner_id, failed_only=True),
        last_successful_refresh_at=(last_success.finished_at if last_success is not None else None),
        next_scheduled_refresh_at=next_refresh,
        refresh_interval_hours=settings.crawl_default_frequency_hours,
        running_refresh=RefreshRunRead.model_validate(running) if running else None,
        exclusion_breakdown=await inventory.counts_by_exclusion_class(owner_id),
        category_breakdown=await inventory.counts_by_category(owner_id),
        failure_breakdown=await inventory.counts_by_failure_status(owner_id),
        stale_sources=int(stale_sources or 0),
    )


async def _count_active_versions(session: AsyncSession, owner_id: uuid.UUID) -> int:
    """Documents retrieval will actually serve.

    An ACTIVE source version is the only honest definition of "indexed": a
    version that was fetched but failed to process is not serving anything.
    """
    from app.db.models import SourceVersion

    count = await session.scalar(
        select(func.count())
        .select_from(SourceVersion)
        .where(SourceVersion.owner_id == owner_id, SourceVersion.status == VersionStatus.ACTIVE)
    )
    return int(count or 0)


async def _count_indexed_pdfs(session: AsyncSession, owner_id: uuid.UUID) -> int:
    """PDFs that reached an ACTIVE version.

    Counted from the inventory's content kind joined to the source, so a PDF
    that was discovered but never fetched is not counted as indexed.
    """
    from app.db.models import DiscoveredUrl, SourceVersion

    count = await session.scalar(
        select(func.count())
        .select_from(DiscoveredUrl)
        .join(SourceVersion, SourceVersion.source_id == DiscoveredUrl.source_id)
        .where(
            DiscoveredUrl.owner_id == owner_id,
            DiscoveredUrl.content_kind == UrlContentKind.PDF,
            SourceVersion.status == VersionStatus.ACTIVE,
        )
    )
    return int(count or 0)


# --------------------------------------------------------------------------- #
# Inventory
# --------------------------------------------------------------------------- #


@router.get(
    "/inventory",
    response_model=Page[DiscoveredUrlRead],
    summary="List the URL inventory (admin)",
)
async def list_inventory(
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    inclusion: UrlInclusion | None = None,
    category: Annotated[str | None, Query(max_length=64)] = None,
    content_kind: UrlContentKind | None = None,
    failed_only: bool = False,
) -> Page[DiscoveredUrlRead]:
    """Paginated, filterable inventory.

    Pagination is mandatory rather than optional: the inventory is thousands of
    rows and an unbounded list endpoint would be a denial-of-service against
    the operator's own browser.
    """
    repository = DiscoveredUrlRepository(session)
    items = await repository.list_for_owner(
        admin.id,
        inclusion=inclusion,
        category=category,
        content_kind=content_kind,
        failed_only=failed_only,
        limit=limit,
        offset=offset,
    )
    total = await repository.count_for_owner(
        admin.id,
        inclusion=inclusion,
        category=category,
        content_kind=content_kind,
        failed_only=failed_only,
    )
    return Page[DiscoveredUrlRead](
        items=[DiscoveredUrlRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/inventory/{url_id}",
    response_model=DiscoveredUrlRead,
    summary="Inspect one inventory entry (admin)",
)
async def get_inventory_entry(
    url_id: uuid.UUID,
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DiscoveredUrlRead:
    row = await DiscoveredUrlRepository(session).get_for_owner(url_id, admin.id)
    if row is None:
        # Same 404 whether it does not exist or belongs to another tenant.
        raise NotFoundError("Inventory entry not found.")
    return DiscoveredUrlRead.model_validate(row)


# --------------------------------------------------------------------------- #
# Refresh runs
# --------------------------------------------------------------------------- #


@router.get(
    "/runs",
    response_model=Page[RefreshRunRead],
    summary="Crawl run history (admin)",
)
async def list_runs(
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> Page[RefreshRunRead]:
    repository = RefreshRunRepository(session)
    items = await repository.list_for_owner(admin.id, limit=limit, offset=offset)
    total = await repository.count_for_owner(admin.id)
    return Page[RefreshRunRead](
        items=[RefreshRunRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/runs/{run_id}",
    response_model=RefreshRunRead,
    summary="Inspect one crawl run (admin)",
)
async def get_run(
    run_id: uuid.UUID,
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> RefreshRunRead:
    run = await RefreshRunRepository(session).get_for_owner(run_id, admin.id)
    if run is None:
        raise NotFoundError("Crawl run not found.")
    return RefreshRunRead.model_validate(run)


# --------------------------------------------------------------------------- #
# Changes
# --------------------------------------------------------------------------- #


@router.get(
    "/changes",
    response_model=Page[ContentChangeRead],
    summary="Detected content changes (admin)",
)
async def list_changes(
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    source_id: uuid.UUID | None = None,
) -> Page[ContentChangeRead]:
    repository = ChangeRepository(session)
    items = await repository.list_for_owner(
        admin.id, source_id=source_id, limit=limit, offset=offset
    )
    total = await repository.count_for_owner(admin.id, source_id=source_id)
    return Page[ContentChangeRead](
        items=[ContentChangeRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


# --------------------------------------------------------------------------- #
# Actions
# --------------------------------------------------------------------------- #


@router.post(
    "/refresh",
    response_model=RefreshAccepted,
    summary="Trigger a corpus refresh (admin)",
)
async def trigger_refresh(
    payload: RefreshRequest,
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> RefreshAccepted:
    """Start a full or selected refresh.

    A refresh already in flight is reported as such rather than queued. Two
    concurrent refreshes would be refused by the database anyway; saying so
    here means the operator is not left waiting for a run that will never
    start.
    """
    runs = RefreshRunRepository(session)
    running = await runs.active_run(admin.id)
    if running is not None:
        return RefreshAccepted(
            dispatched=False,
            already_running=True,
            running_run_id=running.id,
            detail="A refresh is already running. Wait for it to finish.",
        )

    selected = payload.url_ids
    trigger = RefreshTrigger.MANUAL_SELECTED if selected else RefreshTrigger.MANUAL_FULL

    outcome = await dispatch_refresh(
        settings,
        owner_id=admin.id,
        trigger=trigger.value,
        # The administrator's own subject, so a manual refresh is attributable.
        triggered_by=admin.auth_subject,
        url_ids=selected,
    )

    logger.info(
        "admin_refresh_requested",
        admin_user_id=str(admin.id),
        trigger=trigger.value,
        selected=len(selected),
        dispatched=outcome.dispatched,
    )

    if not outcome.dispatched:
        return RefreshAccepted(
            dispatched=False,
            detail=outcome.reason or "The refresh could not be dispatched.",
        )
    return RefreshAccepted(
        dispatched=True,
        detail=(
            f"Refresh dispatched ({trigger.value}). "
            f"{len(selected) or 'All eligible'} URLs will be attempted."
        ),
    )


@router.post(
    "/retry",
    response_model=RetryResult,
    summary="Reset failed URLs so they are retried (admin)",
)
async def retry_failures(
    payload: RetryRequest,
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> RetryResult:
    """Clear failure counters.

    This does not fetch anything. A URL that has failed repeatedly is skipped
    by the crawl queue so one dead link cannot consume every run's budget;
    clearing the counter makes it eligible again on the next refresh.
    """
    repository = DiscoveredUrlRepository(session)

    ids = list(payload.url_ids)
    if payload.all_failed:
        failed = await repository.list_for_owner(admin.id, failed_only=True, limit=500, offset=0)
        ids = [row.id for row in failed]

    reset = await repository.reset_failures(admin.id, ids)
    await session.commit()

    logger.info("admin_retry_requested", admin_user_id=str(admin.id), reset=reset)
    return RetryResult(
        reset=reset,
        detail=f"{reset} URL(s) reset. They become eligible on the next refresh.",
    )
