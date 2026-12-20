"""Repositories for the URL inventory, refresh runs and change history.

Every method takes `owner_id` and filters on it. There is deliberately no
"get by id" that omits the tenant — the same rule the conversation repository
follows, for the same reason: a helper that can be called without a tenant
predicate eventually will be.

The refresh-run repository additionally relies on the partial unique index
`uq_refresh_runs_one_running`. `begin_run` does not check-then-insert; it
inserts and lets PostgreSQL reject the second caller. A check-then-insert has a
window between the two halves, and two schedulers racing through that window is
exactly the duplicate run Step 7 forbids.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    ApprovalStatus,
    ChangeCategory,
    ChangeProcessingStatus,
    ContentChange,
    DiscoveredUrl,
    RefreshRun,
    RefreshRunStatus,
    RefreshTrigger,
    Source,
    UrlContentKind,
    UrlInclusion,
)

__all__ = [
    "ChangeRepository",
    "ConcurrentRefreshError",
    "DiscoveredUrlRepository",
    "RefreshRunRepository",
]


class ConcurrentRefreshError(RuntimeError):
    """A refresh is already running for this tenant."""


class DiscoveredUrlRepository:
    """Reads and writes the URL inventory."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- reads --------------------------------------------------------- #

    async def get_for_owner(self, url_id: uuid.UUID, owner_id: uuid.UUID) -> DiscoveredUrl | None:
        result = await self._session.execute(
            select(DiscoveredUrl).where(
                DiscoveredUrl.id == url_id, DiscoveredUrl.owner_id == owner_id
            )
        )
        return result.scalar_one_or_none()

    async def find_by_canonical(
        self, owner_id: uuid.UUID, canonical_url: str
    ) -> DiscoveredUrl | None:
        result = await self._session.execute(
            select(DiscoveredUrl).where(
                DiscoveredUrl.owner_id == owner_id,
                DiscoveredUrl.canonical_url == canonical_url,
            )
        )
        return result.scalar_one_or_none()

    def _filtered(
        self,
        owner_id: uuid.UUID,
        *,
        inclusion: UrlInclusion | None,
        category: str | None,
        content_kind: UrlContentKind | None,
        failed_only: bool,
    ) -> Select[Any]:
        statement = select(DiscoveredUrl).where(DiscoveredUrl.owner_id == owner_id)
        if inclusion is not None:
            statement = statement.where(DiscoveredUrl.inclusion == inclusion)
        if category is not None:
            statement = statement.where(DiscoveredUrl.page_category == category)
        if content_kind is not None:
            statement = statement.where(DiscoveredUrl.content_kind == content_kind)
        if failed_only:
            statement = statement.where(DiscoveredUrl.failure_count > 0)
        return statement

    async def list_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        inclusion: UrlInclusion | None = None,
        category: str | None = None,
        content_kind: UrlContentKind | None = None,
        failed_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[DiscoveredUrl]:
        statement = (
            self._filtered(
                owner_id,
                inclusion=inclusion,
                category=category,
                content_kind=content_kind,
                failed_only=failed_only,
            )
            .order_by(DiscoveredUrl.priority, DiscoveredUrl.canonical_url)
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(statement)
        return result.scalars().all()

    async def count_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        inclusion: UrlInclusion | None = None,
        category: str | None = None,
        content_kind: UrlContentKind | None = None,
        failed_only: bool = False,
    ) -> int:
        statement = self._filtered(
            owner_id,
            inclusion=inclusion,
            category=category,
            content_kind=content_kind,
            failed_only=failed_only,
        )
        result = await self._session.execute(select(func.count()).select_from(statement.subquery()))
        return int(result.scalar_one())

    async def counts_by_inclusion(self, owner_id: uuid.UUID) -> dict[UrlInclusion, int]:
        """The inventory's headline numbers in one query."""
        result = await self._session.execute(
            select(DiscoveredUrl.inclusion, func.count())
            .where(DiscoveredUrl.owner_id == owner_id)
            .group_by(DiscoveredUrl.inclusion)
        )
        counts = dict.fromkeys(UrlInclusion, 0)
        for inclusion, count in result.all():
            counts[inclusion] = int(count)
        return counts

    async def counts_by_exclusion_class(self, owner_id: uuid.UUID) -> dict[str, int]:
        """Why URLs were excluded, which is the half of the inventory that is
        usually invisible and always the first thing an operator asks about."""
        result = await self._session.execute(
            select(DiscoveredUrl.exclusion_class, func.count())
            .where(
                DiscoveredUrl.owner_id == owner_id,
                DiscoveredUrl.inclusion == UrlInclusion.EXCLUDED,
            )
            .group_by(DiscoveredUrl.exclusion_class)
            .order_by(func.count().desc())
        )
        return {name or "unspecified": int(count) for name, count in result.all()}

    async def counts_by_failure_status(self, owner_id: uuid.UUID) -> dict[str, int]:
        """HTTP status of URLs that are currently failing.

        `failed: 5` on its own cannot be acted on. Five scattered 404s mean
        the sitemap is stale and somebody should prune it; five 403s mean the
        site is refusing this crawler outright and no amount of retrying will
        help — the operator needs to be allowlisted, or to supply the
        documents another way. Those are different jobs, and the dashboard
        should not make an operator open the inventory to tell them apart.

        Keyed by status as a string so a transport failure with no response
        can be reported as "no_response" alongside the numeric codes.
        """
        result = await self._session.execute(
            select(DiscoveredUrl.http_status, func.count())
            .where(
                DiscoveredUrl.owner_id == owner_id,
                DiscoveredUrl.failure_count > 0,
            )
            .group_by(DiscoveredUrl.http_status)
            .order_by(func.count().desc())
        )
        return {
            (str(status) if status is not None else "no_response"): int(count)
            for status, count in result.all()
        }

    async def counts_by_category(self, owner_id: uuid.UUID) -> dict[str, int]:
        result = await self._session.execute(
            select(DiscoveredUrl.page_category, func.count())
            .where(
                DiscoveredUrl.owner_id == owner_id,
                DiscoveredUrl.inclusion == UrlInclusion.INCLUDED,
            )
            .group_by(DiscoveredUrl.page_category)
            .order_by(func.count().desc())
        )
        return {name or "uncategorised": int(count) for name, count in result.all()}

    async def count_crawled(self, owner_id: uuid.UUID) -> int:
        """URLs that have been fetched successfully at least once.

        Distinct from "included" (wanted) and from "indexed" (in retrieval).
        Keeping the three apart is what stops a plan from being reported as an
        achievement.
        """
        result = await self._session.execute(
            select(func.count())
            .select_from(DiscoveredUrl)
            .where(
                DiscoveredUrl.owner_id == owner_id,
                DiscoveredUrl.last_successful_crawl_at.is_not(None),
            )
        )
        return int(result.scalar_one())

    async def count_awaiting_approval(self, owner_id: uuid.UUID) -> int:
        """Relevant URLs that no approved source covers yet.

        The gap between "we want this page" and "we are allowed to fetch it".
        Surfaced explicitly because it is the number that explains why a
        refresh crawled far fewer pages than the inventory contains.
        """
        result = await self._session.execute(
            select(func.count())
            .select_from(DiscoveredUrl)
            .where(
                DiscoveredUrl.owner_id == owner_id,
                DiscoveredUrl.inclusion == UrlInclusion.INCLUDED,
                DiscoveredUrl.source_id.is_(None),
            )
        )
        return int(result.scalar_one())

    async def next_for_crawl(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int,
        only_ids: Sequence[uuid.UUID] | None = None,
        max_failures: int = 5,
    ) -> Sequence[DiscoveredUrl]:
        """The next URLs to fetch, highest priority first.

        Only URLs that are **registered as an approved source** are eligible.
        A relevant URL with no source is the normal resting state of the
        inventory — discovery proposes, an administrator approves — and
        treating it as crawlable would mean every run reported hundreds of
        failures for pages nobody had yet agreed to fetch. It is reported as
        "awaiting approval" on the dashboard instead.

        A URL that has failed `max_failures` times in a row is left out so a
        permanently dead link cannot consume the whole crawl budget on every
        run. It stays in the inventory with its reason, and an operator can
        reset it explicitly.
        """
        statement = (
            select(DiscoveredUrl)
            .where(
                DiscoveredUrl.owner_id == owner_id,
                DiscoveredUrl.inclusion == UrlInclusion.INCLUDED,
                DiscoveredUrl.source_id.is_not(None),
                DiscoveredUrl.failure_count < max_failures,
            )
            .order_by(
                DiscoveredUrl.priority,
                # Never-attempted URLs sort first, then least-recently tried.
                DiscoveredUrl.last_crawl_attempt_at.asc().nulls_first(),
            )
            .limit(limit)
        )
        if only_ids is not None:
            if not only_ids:
                return []
            statement = statement.where(DiscoveredUrl.id.in_(only_ids))
        result = await self._session.execute(statement)
        return result.scalars().all()

    # --- writes -------------------------------------------------------- #

    async def upsert(
        self,
        *,
        owner_id: uuid.UUID,
        canonical_url: str,
        original_url: str,
        discovery_method: str,
        discovered_from_url: str | None = None,
        discovery_depth: int = 0,
        page_category: str | None = None,
        content_kind: UrlContentKind = UrlContentKind.UNKNOWN,
        inclusion: UrlInclusion = UrlInclusion.PENDING,
        inclusion_reason: str | None = None,
        exclusion_class: str | None = None,
        exclusion_reason: str | None = None,
        priority: int = 50,
    ) -> tuple[DiscoveredUrl, bool]:
        """Record a discovered URL. Returns `(row, created)`.

        Re-discovery updates `last_discovered_at` and the classification, but
        never the observed crawl state: a discovery pass has not fetched
        anything, so it must not overwrite an HTTP status or a content hash
        that a crawl established.
        """
        existing = await self.find_by_canonical(owner_id, canonical_url)
        now = datetime.now(UTC)

        if existing is not None:
            existing.last_discovered_at = now
            existing.page_category = page_category
            existing.inclusion = inclusion
            existing.inclusion_reason = inclusion_reason
            existing.exclusion_class = exclusion_class
            existing.exclusion_reason = exclusion_reason
            existing.priority = priority
            # UNKNOWN never overwrites something already established.
            if content_kind is not UrlContentKind.UNKNOWN:
                existing.content_kind = content_kind
            # Keep the shortest known route to a page. Re-finding it deeper in
            # the tree does not make it further away.
            if discovery_depth < existing.discovery_depth:
                existing.discovery_depth = discovery_depth
            await self._session.flush()
            return existing, False

        row = DiscoveredUrl(
            owner_id=owner_id,
            original_url=original_url,
            canonical_url=canonical_url,
            discovery_method=discovery_method,
            discovered_from_url=discovered_from_url,
            discovery_depth=discovery_depth,
            first_discovered_at=now,
            last_discovered_at=now,
            page_category=page_category,
            content_kind=content_kind,
            inclusion=inclusion,
            inclusion_reason=inclusion_reason,
            exclusion_class=exclusion_class,
            exclusion_reason=exclusion_reason,
            priority=priority,
        )
        self._session.add(row)
        await self._session.flush()
        return row, True

    async def record_attempt(
        self,
        row: DiscoveredUrl,
        *,
        succeeded: bool,
        http_status: int | None = None,
        content_type: str | None = None,
        content_hash: str | None = None,
        final_url: str | None = None,
        content_kind: UrlContentKind | None = None,
        failure_reason: str | None = None,
    ) -> None:
        """Write the outcome of one fetch onto the inventory row."""
        now = datetime.now(UTC)
        row.last_crawl_attempt_at = now
        row.http_status = http_status
        if content_type is not None:
            row.content_type = content_type
        if final_url is not None:
            row.final_url = final_url
        if content_kind is not None:
            row.content_kind = content_kind

        if succeeded:
            row.last_successful_crawl_at = now
            row.failure_reason = None
            # Reset rather than decrement: the counter means "consecutive
            # failures", and one success says the URL is reachable again.
            row.failure_count = 0
            if content_hash is not None:
                row.content_hash = content_hash
        else:
            row.failure_reason = failure_reason
            row.failure_count += 1

        await self._session.flush()

    async def attach_source(self, row: DiscoveredUrl, source_id: uuid.UUID) -> None:
        row.source_id = source_id
        await self._session.flush()

    async def attach_approved_sources(self, owner_id: uuid.UUID) -> int:
        """Link inventory rows to the approved source registered for that URL.

        `next_for_crawl` only returns rows with a `source_id`, which is the
        approval gate: discovery proposes URLs, an administrator approves
        them. Nothing in the application ever performed the join, so a tenant
        could approve two hundred sources, run a refresh, and have every run
        report zero eligible URLs — the corpus could not fill at all.

        This does not approve anything. It matches on exact canonical URL and
        only to a source the operator has *already* set to APPROVED, so the
        decision stays theirs; this closes the gap between the decision and
        the inventory row it was about. A URL with no approved source keeps
        `source_id` NULL and remains "awaiting approval" on the dashboard.

        Returns the number of rows newly linked.
        """
        result = await self._session.execute(
            update(DiscoveredUrl)
            .where(
                DiscoveredUrl.owner_id == owner_id,
                DiscoveredUrl.source_id.is_(None),
                DiscoveredUrl.canonical_url.in_(
                    select(Source.canonical_url).where(
                        Source.owner_id == owner_id,
                        Source.approval_status == ApprovalStatus.APPROVED,
                        Source.is_active.is_(True),
                        Source.canonical_url.is_not(None),
                    )
                ),
            )
            .values(
                source_id=(
                    select(Source.id)
                    .where(
                        Source.owner_id == owner_id,
                        Source.approval_status == ApprovalStatus.APPROVED,
                        Source.is_active.is_(True),
                        Source.canonical_url == DiscoveredUrl.canonical_url,
                    )
                    # Two sources may share a canonical URL after a re-import.
                    # Oldest wins, so repeated runs keep choosing the same one
                    # rather than flapping between them.
                    .order_by(Source.created_at.asc())
                    .limit(1)
                    .scalar_subquery()
                )
            )
        )
        await self._session.flush()
        return int(result.rowcount or 0)

    async def reset_failures(self, owner_id: uuid.UUID, ids: Sequence[uuid.UUID]) -> int:
        """Clear the failure counter so retried URLs become eligible again."""
        if not ids:
            return 0
        result = await self._session.execute(
            update(DiscoveredUrl)
            .where(DiscoveredUrl.owner_id == owner_id, DiscoveredUrl.id.in_(ids))
            .values(failure_count=0, failure_reason=None)
        )
        return int(result.rowcount or 0)


class RefreshRunRepository:
    """Batch crawl runs."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def begin_run(
        self,
        *,
        owner_id: uuid.UUID,
        trigger: RefreshTrigger,
        triggered_by: str | None = None,
    ) -> RefreshRun:
        """Start a run, or raise `ConcurrentRefreshError` if one is in flight.

        The uniqueness is the database's job. Two workers can reach this line
        at the same instant; exactly one INSERT survives the partial unique
        index and the loser is told so, rather than both proceeding to crawl
        the same site twice.
        """
        run = RefreshRun(owner_id=owner_id, trigger=trigger, triggered_by=triggered_by)
        self._session.add(run)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConcurrentRefreshError("A refresh is already running.") from exc
        return run

    async def active_run(self, owner_id: uuid.UUID) -> RefreshRun | None:
        result = await self._session.execute(
            select(RefreshRun).where(
                RefreshRun.owner_id == owner_id,
                RefreshRun.status == RefreshRunStatus.RUNNING,
            )
        )
        return result.scalar_one_or_none()

    async def get_for_owner(self, run_id: uuid.UUID, owner_id: uuid.UUID) -> RefreshRun | None:
        result = await self._session.execute(
            select(RefreshRun).where(RefreshRun.id == run_id, RefreshRun.owner_id == owner_id)
        )
        return result.scalar_one_or_none()

    async def list_for_owner(
        self, owner_id: uuid.UUID, *, limit: int = 20, offset: int = 0
    ) -> Sequence[RefreshRun]:
        result = await self._session.execute(
            select(RefreshRun)
            .where(RefreshRun.owner_id == owner_id)
            .order_by(RefreshRun.started_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return result.scalars().all()

    async def count_for_owner(self, owner_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count()).select_from(RefreshRun).where(RefreshRun.owner_id == owner_id)
        )
        return int(result.scalar_one())

    async def last_successful(self, owner_id: uuid.UUID) -> RefreshRun | None:
        """The last run that actually finished.

        `PARTIAL` counts: it crawled real pages and indexed them, it just did
        not get through everything. `FAILED` and `INTERRUPTED` do not, which is
        what keeps a failed run from advancing the freshness clock.
        """
        result = await self._session.execute(
            select(RefreshRun)
            .where(
                RefreshRun.owner_id == owner_id,
                RefreshRun.status.in_(
                    (RefreshRunStatus.SUCCEEDED, RefreshRunStatus.PARTIAL),
                ),
            )
            .order_by(RefreshRun.finished_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def heartbeat(self, run: RefreshRun) -> None:
        run.heartbeat_at = datetime.now(UTC)
        await self._session.flush()

    async def finish(
        self,
        run: RefreshRun,
        *,
        status: RefreshRunStatus,
        failure_summary: str | None = None,
    ) -> None:
        if status is RefreshRunStatus.RUNNING:
            # Defensive: `finish` exists to leave RUNNING. Allowing it to
            # "finish" into RUNNING would let an unfinished run hold the lock
            # while looking complete.
            raise ValueError("finish() cannot leave a run RUNNING.")
        run.status = status
        run.finished_at = datetime.now(UTC)
        run.failure_summary = failure_summary
        await self._session.flush()

    async def reap_stalled(self, *, older_than: timedelta) -> int:
        """Mark runs whose worker died as INTERRUPTED.

        Cross-tenant by necessity: a reaper has no authenticated user. It only
        ever moves a run out of RUNNING, never into a success state, so the
        worst a bug here can do is release a lock early — not invent a result.
        """
        cutoff = datetime.now(UTC) - older_than
        result = await self._session.execute(
            update(RefreshRun)
            .where(
                RefreshRun.status == RefreshRunStatus.RUNNING,
                RefreshRun.heartbeat_at < cutoff,
            )
            .values(
                status=RefreshRunStatus.INTERRUPTED,
                finished_at=datetime.now(UTC),
                failure_summary="No heartbeat; the worker running this refresh stopped.",
            )
        )
        return int(result.rowcount or 0)


class ChangeRepository:
    """Append-only change history."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        *,
        owner_id: uuid.UUID,
        source_id: uuid.UUID,
        category: ChangeCategory,
        affects_retrieval: bool,
        refresh_run_id: uuid.UUID | None = None,
        previous_version_id: uuid.UUID | None = None,
        new_version_id: uuid.UUID | None = None,
        processing_status: ChangeProcessingStatus = ChangeProcessingStatus.DETECTED,
        details: dict[str, Any] | None = None,
    ) -> ContentChange:
        change = ContentChange(
            owner_id=owner_id,
            source_id=source_id,
            refresh_run_id=refresh_run_id,
            previous_version_id=previous_version_id,
            new_version_id=new_version_id,
            category=category,
            affects_retrieval=affects_retrieval,
            processing_status=processing_status,
            details=details or {},
        )
        self._session.add(change)
        await self._session.flush()
        return change

    async def list_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        source_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[ContentChange]:
        statement = select(ContentChange).where(ContentChange.owner_id == owner_id)
        if source_id is not None:
            statement = statement.where(ContentChange.source_id == source_id)
        result = await self._session.execute(
            statement.order_by(ContentChange.detected_at.desc()).limit(limit).offset(offset)
        )
        return result.scalars().all()

    async def count_for_owner(
        self, owner_id: uuid.UUID, *, source_id: uuid.UUID | None = None
    ) -> int:
        statement = (
            select(func.count())
            .select_from(ContentChange)
            .where(ContentChange.owner_id == owner_id)
        )
        if source_id is not None:
            statement = statement.where(ContentChange.source_id == source_id)
        result = await self._session.execute(statement)
        return int(result.scalar_one())

    async def counts_by_category(
        self, owner_id: uuid.UUID, *, since: datetime | None = None
    ) -> dict[ChangeCategory, int]:
        statement = (
            select(ContentChange.category, func.count())
            .where(ContentChange.owner_id == owner_id)
            .group_by(ContentChange.category)
        )
        if since is not None:
            statement = statement.where(ContentChange.detected_at >= since)
        result = await self._session.execute(statement)
        return {category: int(count) for category, count in result.all()}
