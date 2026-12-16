"""Source repository.

Every method takes `owner_id` as a required positional argument and applies it
as a WHERE predicate. There is deliberately no `get(source_id)` without an
owner — an un-scoped accessor is exactly the shape that produced Phase 0
SEC-03, and omitting it means a caller cannot accidentally reach for one.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApprovalStatus, Source, SourceType


class SourceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_for_owner(self, source_id: uuid.UUID, owner_id: uuid.UUID) -> Source | None:
        """Fetch one source, scoped to its owner.

        Returns None both when the row does not exist and when it belongs to
        someone else. The caller maps both to 404, so resource existence does
        not leak across tenants.
        """
        stmt = select(Source).where(Source.id == source_id, Source.owner_id == owner_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        approval_status: ApprovalStatus | None = None,
    ) -> Sequence[Source]:
        stmt = select(Source).where(Source.owner_id == owner_id)
        if approval_status is not None:
            stmt = stmt.where(Source.approval_status == approval_status)
        stmt = stmt.order_by(Source.created_at.desc()).limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def count_for_owner(
        self, owner_id: uuid.UUID, *, approval_status: ApprovalStatus | None = None
    ) -> int:
        stmt = select(func.count(Source.id)).where(Source.owner_id == owner_id)
        if approval_status is not None:
            stmt = stmt.where(Source.approval_status == approval_status)
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def find_by_url(self, owner_id: uuid.UUID, canonical_url: str) -> Source | None:
        stmt = select(Source).where(
            Source.owner_id == owner_id, Source.canonical_url == canonical_url
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        owner_id: uuid.UUID,
        title: str,
        source_type: SourceType,
        canonical_url: str | None = None,
        approval_status: ApprovalStatus = ApprovalStatus.PENDING,
        domain: str | None = None,
        crawl_enabled: bool = False,
        crawl_frequency_hours: int = 24,
    ) -> Source:
        """Create a source.

        `owner_id` comes from the authenticated user, never from the request
        body. The API schema has no `owner_id` field at all, so a client cannot
        even express the attempt.

        `crawl_enabled` defaults to False. Registering a source records that it
        exists; it does not grant permission to fetch it. Fetching needs
        approval *and* this flag — two deliberate acts, so neither alone is
        enough (Step 4).
        """
        source = Source(
            owner_id=owner_id,
            title=title,
            source_type=source_type,
            canonical_url=canonical_url,
            approval_status=approval_status,
            domain=domain,
            crawl_enabled=crawl_enabled,
            crawl_frequency_hours=crawl_frequency_hours,
        )
        self._session.add(source)
        await self._session.flush()
        return source

    # ------------------------------------------------------------------ #
    # Crawl registry (Phase 2)
    # ------------------------------------------------------------------ #

    async def due_for_crawl(self, *, limit: int = 50) -> Sequence[Source]:
        """Sources whose refresh interval has elapsed.

        Cross-tenant by necessity — the scheduler has no authenticated user.
        Every returned row carries its own `owner_id`, and the crawl it triggers
        runs under that owner.

        All four conditions must hold: approved, active, crawl-enabled, and due.
        A source missing any one of them is never fetched.
        """
        now = datetime.now(UTC)
        # `last_crawled_at + frequency <= now`, expressed so PostgreSQL can use
        # the per-row frequency rather than a constant.
        due_predicate = or_(
            Source.last_crawled_at.is_(None),
            Source.last_crawled_at + func.make_interval(0, 0, 0, 0, Source.crawl_frequency_hours)
            <= now,
        )
        stmt = (
            select(Source)
            .where(
                Source.approval_status == ApprovalStatus.APPROVED,
                Source.is_active.is_(True),
                Source.crawl_enabled.is_(True),
                Source.canonical_url.is_not(None),
                due_predicate,
            )
            .order_by(Source.last_crawled_at.asc().nulls_first())
            .limit(limit)
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def get_any_owner(self, source_id: uuid.UUID) -> Source | None:
        """Fetch a source without an owner predicate.

        For administrators only. Every other read goes through
        `get_for_owner`, which applies `owner_id` as a WHERE clause. This one
        exists because approving a source is a cross-tenant act by definition —
        an operator approves sources belonging to users, not to themselves.

        Call sites must be behind `require_admin`. There are two: the approval
        endpoint and its audit read.
        """
        return await self._session.get(Source, source_id)

    async def list_pending_review(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        approval_status: ApprovalStatus = ApprovalStatus.PENDING,
    ) -> Sequence[Source]:
        """Sources across all tenants, for an administrator's review queue.

        Cross-tenant by necessity, like `due_for_crawl`: sources are registered
        by users and reviewed by operators, so a queue scoped to the reviewer's
        own rows would always be empty. Oldest first, so a submission cannot be
        starved by newer ones.

        Admin-only. The only call site is behind `require_admin`.
        """
        stmt = (
            select(Source)
            .where(Source.approval_status == approval_status)
            .order_by(Source.created_at.asc())
            .limit(limit)
            .offset(offset)
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def count_pending_review(
        self, *, approval_status: ApprovalStatus = ApprovalStatus.PENDING
    ) -> int:
        """Cross-tenant count for the admin review queue. Admin-only."""
        stmt = select(func.count(Source.id)).where(Source.approval_status == approval_status)
        return int((await self._session.execute(stmt)).scalar_one())

    async def set_approval(
        self,
        source: Source,
        *,
        status: ApprovalStatus,
        crawl_enabled: bool | None = None,
    ) -> None:
        """Record an approval decision.

        `crawl_enabled` stays a separate act. Approving a source states that
        its content is appropriate to ingest; enabling the crawl states that
        AUra should go and fetch it on a schedule. Collapsing the two would
        mean an approval silently started network traffic.

        Revoking approval always disables the crawl, because the reverse
        asymmetry is dangerous: a source that is no longer approved must not
        keep being fetched by the scheduler.
        """
        source.approval_status = status
        if status is not ApprovalStatus.APPROVED:
            source.crawl_enabled = False
        elif crawl_enabled is not None:
            source.crawl_enabled = crawl_enabled
        await self._session.flush()

    async def mark_crawl_attempted(self, source: Source, *, succeeded: bool) -> None:
        """Record a crawl attempt.

        `last_crawled_at` advances on every attempt including failures, so a
        source that always fails is retried on its normal schedule rather than
        being re-attempted on every single tick.
        """
        now = datetime.now(UTC)
        source.last_crawled_at = now
        if succeeded:
            source.last_successful_crawl_at = now
        await self._session.flush()

    async def set_current_version(
        self, source: Source, *, content_hash: str, version_number: int
    ) -> None:
        """Update the denormalised ACTIVE-version caches.

        Must be called in the same transaction that promotes the version, so
        the cache cannot disagree with `source_versions`.
        """
        source.current_content_hash = content_hash
        source.current_version_number = version_number
        await self._session.flush()

    async def count_active(self, owner_id: uuid.UUID, *, active: bool) -> int:
        stmt = select(func.count(Source.id)).where(
            Source.owner_id == owner_id, Source.is_active.is_(active)
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def count_by_approval(self, owner_id: uuid.UUID) -> dict[ApprovalStatus, int]:
        stmt = (
            select(Source.approval_status, func.count(Source.id))
            .where(Source.owner_id == owner_id)
            .group_by(Source.approval_status)
        )
        rows = (await self._session.execute(stmt)).all()
        return {status: int(count) for status, count in rows}
