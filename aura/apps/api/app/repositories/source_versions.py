"""Source version and crawl run repositories.

These operate on the `source_versions` and `crawl_runs` tables created in
migration `0002_phase2`. No new table is introduced here — the schema already
models the version lifecycle, and this module is the query layer over it.

Like every other repository, each method takes `owner_id` and applies it as a
predicate. The one exception is documented at its definition.

The version lifecycle is a state machine, not an overwrite:

    PENDING ──success──> ACTIVE ──next version──> SUPERSEDED
       │
       └────failure────> FAILED      (the previous ACTIVE is untouched)

`promote` is the only transition that changes what a reader sees, and it runs
in one transaction with the supersede of the outgoing version, so there is no
instant where a source has two ACTIVE versions or none.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models import CrawlRun, CrawlStatus, SourceVersion, VersionStatus

logger = get_logger(__name__)


class SourceVersionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- reads -----------------------------------------------------------

    async def get_for_owner(
        self, version_id: uuid.UUID, owner_id: uuid.UUID
    ) -> SourceVersion | None:
        stmt = select(SourceVersion).where(
            SourceVersion.id == version_id, SourceVersion.owner_id == owner_id
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def active_for_source(
        self, source_id: uuid.UUID, owner_id: uuid.UUID
    ) -> SourceVersion | None:
        """The version a reader should currently see, if any."""
        stmt = select(SourceVersion).where(
            SourceVersion.source_id == source_id,
            SourceVersion.owner_id == owner_id,
            SourceVersion.status == VersionStatus.ACTIVE,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_source(
        self,
        source_id: uuid.UUID,
        owner_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[SourceVersion]:
        """Version history, newest first."""
        stmt = (
            select(SourceVersion)
            .where(SourceVersion.source_id == source_id, SourceVersion.owner_id == owner_id)
            .order_by(SourceVersion.version_number.desc())
            .limit(limit)
            .offset(offset)
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def count_for_source(self, source_id: uuid.UUID, owner_id: uuid.UUID) -> int:
        stmt = select(func.count(SourceVersion.id)).where(
            SourceVersion.source_id == source_id, SourceVersion.owner_id == owner_id
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def next_version_number(self, source_id: uuid.UUID, owner_id: uuid.UUID) -> int:
        """One past the highest number ever used for this source.

        Counts every row, not just live ones, so a failed version still
        consumes its number. Reusing a number would make the history lie about
        what happened and would collide with
        `uq_source_versions_source_number`.
        """
        stmt = select(func.max(SourceVersion.version_number)).where(
            SourceVersion.source_id == source_id, SourceVersion.owner_id == owner_id
        )
        highest = (await self._session.execute(stmt)).scalar_one_or_none()
        return int(highest or 0) + 1

    async def find_by_hash(
        self, source_id: uuid.UUID, owner_id: uuid.UUID, content_hash: str
    ) -> SourceVersion | None:
        """The most recent version with this exact content, if one exists.

        Used by change detection to recognise a page that has reverted to an
        earlier state, which is otherwise indistinguishable from a change.
        """
        stmt = (
            select(SourceVersion)
            .where(
                SourceVersion.source_id == source_id,
                SourceVersion.owner_id == owner_id,
                SourceVersion.content_hash == content_hash,
            )
            .order_by(SourceVersion.version_number.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    # -- writes ----------------------------------------------------------

    async def create_pending(
        self,
        *,
        source_id: uuid.UUID,
        owner_id: uuid.UUID,
        content_hash: str,
        fetched_url: str | None = None,
        title: str | None = None,
        http_status: int | None = None,
        content_type: str | None = None,
        byte_size: int | None = None,
        effective_date: date | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> SourceVersion:
        """Record a newly fetched state, not yet visible to readers.

        PENDING deliberately: nothing is promoted until extraction, chunking
        and embedding have all succeeded. A crash between here and `promote`
        leaves a PENDING row and the previous ACTIVE version still serving.
        """
        version = SourceVersion(
            source_id=source_id,
            owner_id=owner_id,
            version_number=await self.next_version_number(source_id, owner_id),
            content_hash=content_hash,
            status=VersionStatus.PENDING,
            fetched_url=fetched_url,
            title=title,
            http_status=http_status,
            content_type=content_type,
            byte_size=byte_size,
            effective_date=effective_date,
            version_metadata=metadata or {},
        )
        self._session.add(version)
        await self._session.flush()
        return version

    async def attach_document(self, version: SourceVersion, document_id: uuid.UUID) -> None:
        version.document_id = document_id
        await self._session.flush()

    async def promote(self, version: SourceVersion) -> SourceVersion | None:
        """Make `version` the ACTIVE one. Returns the version it superseded.

        The outgoing version is demoted first. `uq_source_versions_one_active`
        is a partial unique index, so if two crawls raced here, the second
        would fail on the constraint rather than produce two ACTIVE rows — the
        database is the arbiter, not application ordering.
        """
        now = datetime.now(UTC)
        previous = await self.active_for_source(version.source_id, version.owner_id)
        if previous is not None and previous.id == version.id:
            return None

        if previous is not None:
            previous.status = VersionStatus.SUPERSEDED
            previous.superseded_at = now
            # Flushed before the promotion so the partial unique index sees the
            # demotion first; otherwise both rows are momentarily ACTIVE.
            await self._session.flush()

        version.status = VersionStatus.ACTIVE
        version.activated_at = now
        version.error_message = None
        await self._session.flush()

        logger.info(
            "source_version_promoted",
            version_number=version.version_number,
            superseded=previous.version_number if previous else None,
        )
        return previous

    async def mark_failed(self, version: SourceVersion, error: str) -> None:
        """Fail a version without touching whatever is currently ACTIVE.

        This is the Step 8 guarantee in one method: a bad crawl costs a FAILED
        row, never the last good content.
        """
        if version.status is VersionStatus.ACTIVE:
            # Refusing rather than silently demoting: this would remove the
            # only version readers can see, and no caller legitimately wants
            # that as a side effect of an error path.
            raise ValueError("refusing to fail the ACTIVE version; promote a replacement instead")
        version.status = VersionStatus.FAILED
        version.error_message = error[:2000]
        await self._session.flush()


class CrawlRunRepository:
    """Audit trail of crawl attempts, including the ones that did nothing."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def start(
        self,
        *,
        source_id: uuid.UUID,
        owner_id: uuid.UUID,
        job_id: uuid.UUID | None = None,
    ) -> CrawlRun:
        run = CrawlRun(
            source_id=source_id,
            owner_id=owner_id,
            job_id=job_id,
            status=CrawlStatus.FAILED,  # overwritten by `finish`; see below
        )
        self._session.add(run)
        await self._session.flush()
        return run

    async def finish(
        self,
        run: CrawlRun,
        *,
        status: CrawlStatus,
        http_status: int | None = None,
        content_hash: str | None = None,
        bytes_fetched: int | None = None,
        source_version_id: uuid.UUID | None = None,
        error_message: str | None = None,
    ) -> CrawlRun:
        """Close out a run.

        A run starts as FAILED so that a process killed mid-crawl leaves a row
        that reads as failed rather than as success. The optimistic default
        would quietly turn a crash into a clean record.
        """
        run.status = status
        run.http_status = http_status
        run.content_hash = content_hash
        run.bytes_fetched = bytes_fetched
        run.source_version_id = source_version_id
        run.error_message = error_message[:2000] if error_message else None
        run.finished_at = datetime.now(UTC)
        if run.started_at is not None and run.finished_at is not None:
            delta = run.finished_at - run.started_at
            run.duration_ms = max(0, int(delta.total_seconds() * 1000))
        await self._session.flush()
        return run

    async def list_for_source(
        self,
        source_id: uuid.UUID,
        owner_id: uuid.UUID,
        *,
        limit: int = 20,
    ) -> Sequence[CrawlRun]:
        stmt = (
            select(CrawlRun)
            .where(CrawlRun.source_id == source_id, CrawlRun.owner_id == owner_id)
            .order_by(CrawlRun.started_at.desc())
            .limit(limit)
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def latest_for_source(self, source_id: uuid.UUID, owner_id: uuid.UUID) -> CrawlRun | None:
        runs = await self.list_for_source(source_id, owner_id, limit=1)
        return runs[0] if runs else None

    async def count_by_status(self, owner_id: uuid.UUID) -> dict[CrawlStatus, int]:
        stmt = (
            select(CrawlRun.status, func.count(CrawlRun.id))
            .where(CrawlRun.owner_id == owner_id)
            .group_by(CrawlRun.status)
        )
        rows = (await self._session.execute(stmt)).all()
        return {status: int(count) for status, count in rows}
