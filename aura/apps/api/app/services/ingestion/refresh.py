"""Batch corpus refresh: discover, crawl, detect change, index.

This is the level above `CrawlService`, which crawls exactly one registered
source and knows nothing about batches. A refresh is the thing an operator
means by "last night's crawl": it opens a run, works through the eligible
inventory in priority order, records what happened to each URL, and closes the
run with counts that were actually observed.

Three rules shape the implementation.

**A run that did not finish is never a success.** `RefreshRunStatus.RUNNING` is
not an outcome, `finish()` refuses to leave a run RUNNING, and the freshness
clock is read from the last run that reached SUCCEEDED or PARTIAL. A crash
therefore leaves a RUNNING row for the reaper to mark INTERRUPTED — it does not
leave a row that looks like last night's success.

**Only one refresh at a time.** The lock is the partial unique index on
`refresh_runs`, so two workers racing both call INSERT and PostgreSQL picks the
winner. There is no check-then-act window.

**Nothing is counted that did not happen.** Every counter is incremented from an
observed outcome. A URL that was refused, skipped or failed increments the
failure counters and nothing else; there is no path that reports an attempt as
an index.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import (
    ApprovalStatus,
    ChangeCategory,
    ChangeProcessingStatus,
    Chunk,
    CrawlStatus,
    DiscoveredUrl,
    RefreshRun,
    RefreshRunStatus,
    RefreshTrigger,
    Source,
    SourceVersion,
    UrlContentKind,
    UrlInclusion,
    VersionStatus,
)
from app.repositories.inventory import (
    ChangeRepository,
    ConcurrentRefreshError,
    DiscoveredUrlRepository,
    RefreshRunRepository,
)
from app.services.ingestion.changes import categorise_change
from app.services.ingestion.crawl import CrawlError, CrawlResult, CrawlService
from app.services.ingestion.discovery.inventory import (
    DiscoveryReport,
    sync_search_hits,
    sync_sitemaps_from_disk,
)
from app.services.ingestion.discovery.search import build_search_provider
from app.services.ingestion.web.urls import InvalidURLError, canonicalize_url

logger = get_logger(__name__)

__all__ = ["ConcurrentRefreshError", "RefreshReport", "RefreshService"]


def _host_of(url: str) -> str | None:
    """The host of a configured sitemap root, or None if it is unusable.

    Used to decide which domains search discovery should ask about, so that the
    search source is pointed at exactly the sites the operator already
    configured rather than at anything a caller supplies.
    """
    try:
        return canonicalize_url(url).host
    except InvalidURLError:
        return None


#: How many inventory rows one run will attempt. Bounded so a refresh is a
#: predictable amount of work and a backlog is drained over several runs rather
#: than dumped at the origin in one burst.
DEFAULT_MAX_URLS = 250

#: The run heartbeats every N URLs so the reaper can tell a slow run from a
#: dead one without a write per URL.
_HEARTBEAT_EVERY = 10


@dataclass(slots=True)
class RefreshReport:
    """What one refresh actually did. Every number is observed, not planned."""

    run_id: uuid.UUID
    status: RefreshRunStatus
    urls_discovered: int = 0
    urls_eligible: int = 0
    urls_crawled: int = 0
    urls_changed: int = 0
    urls_unchanged: int = 0
    urls_failed: int = 0
    documents_indexed: int = 0
    pdfs_discovered: int = 0
    pdfs_indexed: int = 0
    embeddings_created: int = 0
    #: Failure reason -> count. Keeps "why did this run fail?" answerable
    #: without reading per-source rows.
    failures: dict[str, int] = field(default_factory=dict)
    failure_summary: str | None = None

    def note_failure(self, reason: str) -> None:
        key = reason[:120]
        self.failures[key] = self.failures.get(key, 0) + 1


class RefreshService:
    """Runs one batch refresh for one tenant."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        crawl_service: CrawlService | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._crawler = crawl_service or CrawlService(session=session, settings=settings)
        self._inventory = DiscoveredUrlRepository(session)
        self._runs = RefreshRunRepository(session)
        self._changes = ChangeRepository(session)

    # ------------------------------------------------------------------ #
    # Entry point
    # ------------------------------------------------------------------ #

    async def run(
        self,
        *,
        owner_id: uuid.UUID,
        trigger: RefreshTrigger,
        triggered_by: str | None = None,
        only_url_ids: Sequence[uuid.UUID] | None = None,
        max_urls: int = DEFAULT_MAX_URLS,
        discover: bool = True,
    ) -> RefreshReport:
        """Open a run, work the inventory, and close the run honestly.

        Raises `ConcurrentRefreshError` when a refresh is already in flight —
        the caller decides whether that is an error or a no-op.
        """
        run = await self._runs.begin_run(
            owner_id=owner_id, trigger=trigger, triggered_by=triggered_by
        )
        # Committed immediately so the lock is visible to other workers while
        # this run does its (long) work.
        await self._session.commit()

        report = RefreshReport(run_id=run.id, status=RefreshRunStatus.RUNNING)

        try:
            if discover:
                await self._discover(owner_id=owner_id, report=report)

            await self._crawl_batch(
                owner_id=owner_id,
                run=run,
                report=report,
                only_url_ids=only_url_ids,
                max_urls=max_urls,
            )
        except Exception as exc:
            logger.exception("refresh_run_failed", run_id=str(run.id))
            report.status = RefreshRunStatus.FAILED
            report.failure_summary = f"{type(exc).__name__}: {exc}"[:500]
            await self._close(run, report)
            raise

        report.status = self._final_status(report)
        await self._close(run, report)
        return report

    # ------------------------------------------------------------------ #
    # Phases
    # ------------------------------------------------------------------ #

    async def _discover(self, *, owner_id: uuid.UUID, report: RefreshReport) -> None:
        """Refresh the URL inventory from every configured discovery source.

        Sitemaps first, then — only if an operator has configured a licensed
        search API — URLs that are publicly indexed but absent from the
        sitemap. Each source is independent: a failure or an empty result in
        one must not stop the others, because the whole point of having several
        is that no single one sees the entire site.

        Skipped silently when no sitemap directory is configured — a deployment
        without captured sitemaps should still be able to re-crawl the sources
        it already knows about.
        """
        directory = Path(self._settings.crawl_sitemap_dir)
        roots = list(self._settings.crawl_sitemap_roots)
        discovery = DiscoveryReport()
        ran_any = False

        if directory.is_dir() and roots:
            discovery.merge(
                await sync_sitemaps_from_disk(
                    self._inventory, owner_id=owner_id, directory=directory, roots=roots
                )
            )
            await self._session.commit()
            ran_any = True
        else:
            logger.info("refresh_discovery_skipped", reason="no sitemap directory")

        search = await self._discover_via_search(owner_id=owner_id)
        if search is not None:
            discovery.merge(search)
            await self._session.commit()
            ran_any = True

        if not ran_any:
            return

        # Join the inventory to the approvals an administrator has already
        # made. Without this a run finds hundreds of included URLs and zero
        # eligible ones, because eligibility requires a source link and
        # nothing ever created it.
        linked = await self._inventory.attach_approved_sources(owner_id)
        await self._session.commit()

        report.urls_discovered = discovery.seen
        report.pdfs_discovered += discovery.pdfs
        logger.info(
            "refresh_discovery_complete",
            seen=discovery.seen,
            created=discovery.created,
            included=discovery.included,
            excluded=discovery.excluded,
            linked_to_approved_source=linked,
        )

    async def _discover_via_search(self, *, owner_id: uuid.UUID) -> DiscoveryReport | None:
        """URLs a licensed search API knows about that the sitemap does not.

        Returns None when search discovery is off, which is the default and is
        not an error. Any failure inside the provider is already swallowed
        there into an empty list; the broad guard here is the second half of
        the same promise — a refresh that discovered and crawled successfully
        must not be failed by an optional extra source.
        """
        provider = build_search_provider(self._settings)
        if not provider.available:
            return None

        domains = sorted(
            {
                host
                for host in (_host_of(root) for root in self._settings.crawl_sitemap_roots)
                if host
            }
        )
        if not domains:
            return None

        merged = DiscoveryReport()
        for domain in domains:
            try:
                hits = await provider.search_site(
                    domain, limit=self._settings.crawl_search_max_results
                )
            except Exception as exc:  # optional source: never fatal to a refresh
                logger.warning(
                    "refresh_search_discovery_failed",
                    provider=provider.name,
                    error=type(exc).__name__,
                )
                continue
            if not hits:
                continue
            merged.merge(await sync_search_hits(self._inventory, hits, owner_id=owner_id))

        logger.info(
            "refresh_search_discovery_complete",
            provider=provider.name,
            domains=len(domains),
            seen=merged.seen,
            created=merged.created,
        )
        return merged

    async def _crawl_batch(
        self,
        *,
        owner_id: uuid.UUID,
        run: RefreshRun,
        report: RefreshReport,
        only_url_ids: Sequence[uuid.UUID] | None,
        max_urls: int,
    ) -> None:
        candidates = await self._inventory.next_for_crawl(
            owner_id, limit=max_urls, only_ids=only_url_ids
        )
        report.urls_eligible = len(candidates)

        for index, row in enumerate(candidates, start=1):
            await self._crawl_one(owner_id=owner_id, run=run, row=row, report=report)

            if index % _HEARTBEAT_EVERY == 0:
                await self._runs.heartbeat(run)
                await self._session.commit()

    async def _crawl_one(
        self,
        *,
        owner_id: uuid.UUID,
        run: RefreshRun,
        row: DiscoveredUrl,
        report: RefreshReport,
    ) -> None:
        """Crawl one inventory row and record what happened.

        A URL with no registered, approved source cannot reach here — the crawl
        queue filters those out, because "nobody has approved this page yet" is
        the inventory's normal resting state and not a crawl failure. The guard
        below is defensive only: it skips rather than counting a failure, so a
        future caller that passes an unapproved row cannot turn a healthy run
        into a reported disaster.
        """
        if row.source_id is None:
            logger.warning("refresh_skipped_unregistered", url_id=str(row.id))
            return

        try:
            result = await self._crawler.crawl(row.source_id, owner_id)
        except CrawlError as exc:
            await self._inventory.record_attempt(
                row, succeeded=False, failure_reason=str(exc)[:500]
            )
            await self._session.commit()
            report.note_failure(f"crawl error: {type(exc).__name__}")
            report.urls_failed += 1
            return
        except Exception as exc:
            # A transport failure on one page is expected during a long crawl.
            # It is recorded against that URL and the run continues; letting it
            # propagate would discard every page already indexed.
            #
            # The HTTP status is pulled off the exception where there is one:
            # "403" and "connection reset" are the same shape of failure here
            # but have completely different remedies, and an inventory that
            # recorded neither would leave an operator guessing.
            status_code = getattr(exc, "status_code", None)
            logger.warning(
                "refresh_url_failed",
                source_id=str(row.source_id),
                error=type(exc).__name__,
                http_status=status_code,
            )
            await self._session.rollback()
            fresh = await self._inventory.get_for_owner(row.id, owner_id)
            if fresh is not None:
                await self._inventory.record_attempt(
                    fresh,
                    succeeded=False,
                    http_status=status_code if isinstance(status_code, int) else None,
                    failure_reason=f"{type(exc).__name__}: {exc}"[:500],
                )
                await self._session.commit()
            report.note_failure(
                f"HTTP {status_code}" if isinstance(status_code, int) else type(exc).__name__
            )
            report.urls_failed += 1
            return

        await self._record_result(owner_id=owner_id, run=run, row=row, result=result, report=report)
        await self._session.commit()

    async def _record_result(
        self,
        *,
        owner_id: uuid.UUID,
        run: RefreshRun,
        row: DiscoveredUrl,
        result: CrawlResult,
        report: RefreshReport,
    ) -> None:
        """Translate one `CrawlResult` into inventory state and counters."""
        succeeded = result.status in (
            CrawlStatus.SUCCESS_CHANGED,
            CrawlStatus.SUCCESS_UNCHANGED,
        )
        kind = _content_kind(result)

        await self._inventory.record_attempt(
            row,
            succeeded=succeeded,
            http_status=result.http_status,
            content_hash=result.content_hash,
            content_kind=kind,
            failure_reason=None if succeeded else (result.message or result.status.value)[:500],
        )

        if not succeeded:
            report.urls_failed += 1
            report.note_failure(result.message or result.status.value)
            return

        report.urls_crawled += 1
        report.embeddings_created += result.embeddings_created

        if result.status is CrawlStatus.SUCCESS_UNCHANGED:
            # The important half of change detection: an unchanged page is not
            # re-embedded and not re-indexed, and it says so.
            report.urls_unchanged += 1
            return

        report.urls_changed += 1
        if result.document_id is not None:
            report.documents_indexed += 1
            if kind is UrlContentKind.PDF:
                report.pdfs_indexed += 1

        await self._record_change(owner_id=owner_id, run=run, row=row, result=result)

    async def _record_change(
        self,
        *,
        owner_id: uuid.UUID,
        run: RefreshRun,
        row: DiscoveredUrl,
        result: CrawlResult,
    ) -> None:
        """Categorise and store what changed.

        The previous and new texts are read back from the chunks of the two
        versions' documents, which is the only place the extracted text lives
        after ingestion. A first version has no predecessor, and reporting that
        honestly as `NEW_PAGE` matters: calling it a rate change would put a
        page's mere arrival into the rates feed.
        """
        versions = await self._recent_versions(owner_id=owner_id, source_id=row.source_id)
        new_version = next(
            (version for version in versions if version.content_hash == result.content_hash),
            None,
        )
        previous = next(
            (
                version
                for version in versions
                if new_version is not None and version.id != new_version.id
            ),
            None,
        )

        # A version that reached ACTIVE is the one retrieval serves. Anything
        # else changed the history but not the answers.
        affects_retrieval = new_version is not None and new_version.status is VersionStatus.ACTIVE

        if previous is None:
            await self._changes.record(
                owner_id=owner_id,
                source_id=row.source_id or uuid.UUID(int=0),
                refresh_run_id=run.id,
                previous_version_id=None,
                new_version_id=new_version.id if new_version else None,
                category=ChangeCategory.NEW_PAGE,
                affects_retrieval=affects_retrieval,
                processing_status=(
                    ChangeProcessingStatus.INDEXED
                    if affects_retrieval
                    else ChangeProcessingStatus.DETECTED
                ),
                details={"version_number": result.version_number},
            )
            return

        previous_text = await self._version_text(previous)
        new_text = await self._version_text(new_version) if new_version else ""
        verdict = categorise_change(previous_text, new_text)

        await self._changes.record(
            owner_id=owner_id,
            source_id=row.source_id or uuid.UUID(int=0),
            refresh_run_id=run.id,
            previous_version_id=previous.id,
            new_version_id=new_version.id if new_version else None,
            category=verdict.primary,
            affects_retrieval=affects_retrieval,
            processing_status=(
                ChangeProcessingStatus.INDEXED
                if affects_retrieval
                else ChangeProcessingStatus.DETECTED
            ),
            details={
                "categories": [category.value for category in verdict.categories],
                "material": verdict.material,
                **verdict.details,
            },
        )

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    async def _recent_versions(
        self, *, owner_id: uuid.UUID, source_id: uuid.UUID | None
    ) -> list[SourceVersion]:
        if source_id is None:
            return []
        result = await self._session.execute(
            select(SourceVersion)
            .where(SourceVersion.source_id == source_id, SourceVersion.owner_id == owner_id)
            .order_by(SourceVersion.version_number.desc())
            .limit(2)
        )
        return list(result.scalars().all())

    async def _version_text(self, version: SourceVersion | None) -> str:
        """Reassemble a version's extracted text from its chunks."""
        if version is None or version.document_id is None:
            return ""
        result = await self._session.execute(
            select(Chunk.content)
            .where(Chunk.document_id == version.document_id)
            .order_by(Chunk.chunk_index)
        )
        return "\n".join(result.scalars().all())

    def _final_status(self, report: RefreshReport) -> RefreshRunStatus:
        """Decide the run's outcome from what it observed.

        PARTIAL exists so a run that did real work *and* hit real failures is
        not rounded to either extreme. Rounding up would hide failures; rounding
        down would stop the freshness clock on a run that genuinely indexed
        pages.
        """
        if report.urls_eligible == 0:
            # Nothing to do is a completed run, not a failure.
            return RefreshRunStatus.SUCCEEDED
        if report.urls_failed == 0:
            return RefreshRunStatus.SUCCEEDED
        if report.urls_crawled == 0:
            return RefreshRunStatus.FAILED
        return RefreshRunStatus.PARTIAL

    async def _close(self, run: RefreshRun, report: RefreshReport) -> None:
        """Write the counters and the outcome, then release the lock."""
        run.urls_discovered = report.urls_discovered
        run.urls_eligible = report.urls_eligible
        run.urls_crawled = report.urls_crawled
        run.urls_changed = report.urls_changed
        run.urls_unchanged = report.urls_unchanged
        run.urls_failed = report.urls_failed
        run.documents_indexed = report.documents_indexed
        run.pdfs_discovered = report.pdfs_discovered
        run.pdfs_indexed = report.pdfs_indexed

        summary = report.failure_summary or _summarise_failures(report.failures)
        await self._runs.finish(run, status=report.status, failure_summary=summary)
        await self._session.commit()

        logger.info(
            "refresh_run_finished",
            run_id=str(run.id),
            status=report.status.value,
            crawled=report.urls_crawled,
            changed=report.urls_changed,
            failed=report.urls_failed,
        )


def _content_kind(result: CrawlResult) -> UrlContentKind | None:
    """What the fetch proved the URL to be, if anything.

    Returns `None` rather than `UNKNOWN` when the crawl did not establish a
    type, so `record_attempt` leaves an earlier, better answer in place.
    """
    content_type = str(result.metadata.get("content_type") or "").lower()
    if not content_type:
        return None
    if "pdf" in content_type:
        return UrlContentKind.PDF
    if "html" in content_type or "xml" in content_type:
        return UrlContentKind.HTML
    return UrlContentKind.OTHER


def _summarise_failures(failures: dict[str, int]) -> str | None:
    """A short, operator-facing summary. Never contains page content."""
    if not failures:
        return None
    ranked = sorted(failures.items(), key=lambda item: item[1], reverse=True)
    parts = [f"{reason} ({count})" for reason, count in ranked[:5]]
    return "; ".join(parts)[:500]


async def last_successful_refresh(session: AsyncSession, owner_id: uuid.UUID) -> datetime | None:
    """When the corpus was last refreshed successfully.

    Reads only SUCCEEDED/PARTIAL runs, which is what keeps a failed run from
    advancing the freshness clock.
    """
    run = await RefreshRunRepository(session).last_successful(owner_id)
    return run.finished_at if run else None


async def corpus_counts(session: AsyncSession, owner_id: uuid.UUID) -> dict[str, Any]:
    """Headline numbers for the admin dashboard, read live from the database.

    Every value here is a query. Nothing on the dashboard is a constant, which
    is the point: a hardcoded count is indistinguishable from a working
    pipeline right up until someone checks.
    """
    inventory = DiscoveredUrlRepository(session)
    inclusion_counts = await inventory.counts_by_inclusion(owner_id)

    approved_count = await session.scalar(
        select(func.count())
        .select_from(Source)
        .where(
            Source.owner_id == owner_id,
            Source.approval_status == ApprovalStatus.APPROVED,
        )
    )
    # An ACTIVE version is exactly "a document retrieval will actually serve",
    # which is the only honest definition of "indexed".
    indexed_count = await session.scalar(
        select(func.count())
        .select_from(SourceVersion)
        .where(
            SourceVersion.owner_id == owner_id,
            SourceVersion.status == VersionStatus.ACTIVE,
        )
    )

    return {
        "discovered": sum(inclusion_counts.values()),
        "relevant": inclusion_counts.get(UrlInclusion.INCLUDED, 0),
        "excluded": inclusion_counts.get(UrlInclusion.EXCLUDED, 0),
        "pending": inclusion_counts.get(UrlInclusion.PENDING, 0),
        "approved_sources": int(approved_count or 0),
        "crawled": await inventory.count_crawled(owner_id),
        "indexed_documents": int(indexed_count or 0),
        "pdfs_discovered": await inventory.count_for_owner(
            owner_id, content_kind=UrlContentKind.PDF
        ),
        "failed": await inventory.count_for_owner(owner_id, failed_only=True),
    }
