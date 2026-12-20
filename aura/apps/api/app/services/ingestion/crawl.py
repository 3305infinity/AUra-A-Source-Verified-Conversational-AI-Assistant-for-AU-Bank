"""Crawling one approved source, end to end.

Sequence for a single source — there is no link discovery anywhere in this
module, by design (Step 11: "Do not create a broad crawler that discovers
unrestricted links across the bank website"). AUra fetches exactly the URLs an
operator registered and approved, and nothing else:

    fetch (policy-enforced)
      → extract text and compute a stable content hash
      → compare against the ACTIVE version
      → unchanged?  record the run, stop
      → changed?    open a PENDING version
                      → store the bytes
                      → create a document bound to that version
                      → run the normal ingestion pipeline
                      → success: promote;  failure: mark FAILED

The previous ACTIVE version keeps serving for the whole of that last step. If
anything fails, it is still serving, and the failed attempt is a FAILED row
rather than a hole where the content used to be.

Error handling splits deliberately:

* **Policy refusals** (not approved, robots disallow, SSRF, a login URL) are
  recorded as a SKIPPED crawl run and returned, not raised. Retrying would
  never help, and raising would spin the job through its retry budget to reach
  the same answer.
* **Transport failures** (timeout, 5xx, connection reset) are recorded as a
  FAILED run and then re-raised, so the job's normal retry policy applies.

Crawled bytes are untrusted throughout. They are stored and parsed, never
executed, and every resulting chunk carries `untrusted: True`.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import (
    ApprovalStatus,
    CrawlStatus,
    DiscoveredUrl,
    Document,
    ProcessingStatus,
    Source,
    SourceType,
)
from app.repositories.documents import DocumentRepository
from app.repositories.inventory import DiscoveredUrlRepository
from app.repositories.source_versions import CrawlRunRepository
from app.repositories.sources import SourceRepository
from app.services.ingestion.discovery.inventory import sync_links
from app.services.ingestion.discovery.links import DiscoveredLink, extract_links
from app.services.ingestion.normalization import content_fingerprint
from app.services.ingestion.pipeline import build_pipeline
from app.services.ingestion.versioning import ChangeDecision, VersioningService
from app.services.ingestion.web.fetcher import (
    ConditionalValidators,
    FetchFailedError,
    FetchNotModifiedError,
    FetchRefusedError,
    FetchResult,
    WebFetcher,
)
from app.services.ingestion.web.renderer import (
    RenderFailedError,
    RenderRefusedError,
    RenderUnavailableError,
    render_page,
    rendering_available,
)
from app.services.storage import StorageBackend, build_storage

logger = get_logger(__name__)


def _title_for_pdf(canonical_url: str, anchor_text: str | None) -> str:
    """A human-readable title for an auto-registered PDF source.

    Prefers the anchor text the page used, because that is what a reader of
    the site saw; falls back to the filename, which is at least stable.
    """
    label = (anchor_text or "").strip()
    if label:
        return label[:255]
    name = urlsplit(canonical_url).path.rsplit("/", 1)[-1]
    return (name or canonical_url)[:255]


#: Content types parsed as HTML. Mirrors `FetchResult.is_html`, and is the
#: switch that selects normalised-text hashing over raw-byte hashing.
_HTML_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml"})

#: Extension by content type, so the registry resolves the right extractor.
_EXTENSION_BY_TYPE = {
    "text/html": ".html",
    "application/xhtml+xml": ".html",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
}


#: Refusal code -> crawl status. Each has a different remedy, so they are not
#: collapsed into one SKIPPED. Codes come from `WebFetcher`; anything
#: unrecognised falls back to SKIPPED_NOT_APPROVED, which is the safe reading.
_REFUSAL_STATUS = {
    "robots_disallowed": CrawlStatus.SKIPPED_ROBOTS,
    "not_approved": CrawlStatus.SKIPPED_NOT_APPROVED,
    "invalid_url": CrawlStatus.SKIPPED_NOT_APPROVED,
    "ssrf_blocked": CrawlStatus.SKIPPED_NOT_APPROVED,
    # These three describe a response we cannot use rather than a source we
    # may not touch, so they are failures of the attempt, not policy skips.
    "unsupported_content_type": CrawlStatus.FAILED,
    "response_too_large": CrawlStatus.FAILED,
    "too_many_redirects": CrawlStatus.FAILED,
}


class CrawlError(RuntimeError):
    """A crawl could not be carried out at all."""


@dataclass(frozen=True, slots=True)
class ContentFingerprint:
    """What a payload hashes to, plus what could be read off it."""

    content_hash: str
    title: str | None
    effective_date: date | None
    metadata: dict[str, Any]


def precheck_source(source: Source) -> str | None:
    """Reasons not to ingest a source that are knowable without any IO.

    Shared by crawling and by the supplied-document import, so an operator
    cannot route content around the approval gate by handing over a file
    instead of letting AUra fetch it. `crawl_enabled` is deliberately *not*
    checked here: it pauses the scheduler, not an explicit, authorised act.
    """
    if not source.canonical_url:
        return "Source has no canonical URL to fetch."
    if not source.is_active:
        return "Source is not active."
    if source.approval_status is not ApprovalStatus.APPROVED:
        return (
            f"Source approval status is '{source.approval_status.value}'. "
            "Only approved sources are crawled."
        )
    return None


def fingerprint_content(
    content: bytes,
    *,
    content_type: str,
    source_url: str,
    retrieved_at: datetime,
) -> ContentFingerprint | None:
    """Compute the comparison hash for a payload, however it arrived.

    Returns None when the content yielded nothing usable.

    The hash basis differs by type, and the difference is the point:

    * **HTML** is parsed first, and the hash is of the extracted, normalised
      *text*. A page is a rendered template — reflowed markup, a rotated
      banner or a CSRF token must not read as a content change, or every
      crawl would re-embed the whole corpus.
    * **PDF and other binaries** are hashed as raw bytes. These are published
      artefacts, not templates: if the bytes changed, the file was
      republished, and there is no boilerplate to normalise away. Parsing
      them here just to hash would also mean extracting twice, since the
      pipeline extracts again downstream.

    The same function serves crawled and supplied content on purpose: a PDF
    handed over by the bank must produce the same hash as the identical PDF
    fetched from the site, or the two delivery routes would each build their
    own version history for one document.
    """
    if content_type in _HTML_CONTENT_TYPES:
        from app.services.ingestion.extractors.text import decode_bytes
        from app.services.ingestion.web.html import extract_html

        html, _encoding, _lossy = decode_bytes(content)
        extraction = extract_html(
            html,
            source_url=source_url,
            crawled_at=retrieved_at.isoformat(),
        )
        if not extraction.text.strip():
            return None
        return ContentFingerprint(
            content_hash=content_fingerprint(extraction.text),
            title=extraction.title,
            effective_date=extraction.effective_date,
            metadata={
                "hash_basis": "normalised_text",
                "section_count": extraction.metadata.get("section_count"),
                "table_count": extraction.metadata.get("table_count"),
            },
        )

    if not content:
        return None
    return ContentFingerprint(
        content_hash=hashlib.sha256(content).hexdigest(),
        title=None,
        effective_date=None,
        metadata={"hash_basis": "raw_bytes"},
    )


@dataclass(frozen=True, slots=True)
class CrawlResult:
    source_id: uuid.UUID
    status: CrawlStatus
    decision: ChangeDecision | None = None
    version_number: int | None = None
    document_id: uuid.UUID | None = None
    content_hash: str | None = None
    http_status: int | None = None
    bytes_fetched: int | None = None
    chunks_created: int = 0
    embeddings_created: int = 0
    embeddings_reused: int = 0
    message: str | None = None
    warnings: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return self.status is CrawlStatus.SUCCESS_CHANGED

    def as_detail(self) -> dict[str, object]:
        """Flatten into the job's stored result.

        Counts are the real ones. A crawl that changed nothing says so rather
        than reporting a success with invented numbers.
        """
        return {
            "source_id": str(self.source_id),
            "crawl_status": self.status.value,
            "change_decision": self.decision.value if self.decision else None,
            "version_number": self.version_number,
            "document_id": str(self.document_id) if self.document_id else None,
            "content_hash": self.content_hash,
            "http_status": self.http_status,
            "bytes_fetched": self.bytes_fetched,
            "chunks_created": self.chunks_created,
            "embeddings_created": self.embeddings_created,
            "embeddings_reused": self.embeddings_reused,
            "warnings": list(self.warnings[:20]),
            "message": self.message,
        }


class CrawlService:
    """Crawls one registered source. Never discovers new URLs."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        fetcher: WebFetcher | None = None,
        storage: StorageBackend | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._fetcher = fetcher or WebFetcher(settings)
        self._storage = storage or build_storage(settings)
        self._sources = SourceRepository(session)
        self._runs = CrawlRunRepository(session)
        self._versioning = VersioningService(session)

    async def crawl(
        self,
        source_id: uuid.UUID,
        owner_id: uuid.UUID,
        *,
        job_id: uuid.UUID | None = None,
    ) -> CrawlResult:
        source = await self._sources.get_for_owner(source_id, owner_id)
        if source is None:
            raise CrawlError("source not found for this owner")

        run = await self._runs.start(source_id=source_id, owner_id=owner_id, job_id=job_id)

        refusal = precheck_source(source)
        if refusal is not None:
            await self._runs.finish(
                run, status=CrawlStatus.SKIPPED_NOT_APPROVED, error_message=refusal
            )
            await self._sources.mark_crawl_attempted(source, succeeded=False)
            return CrawlResult(
                source_id=source_id,
                status=CrawlStatus.SKIPPED_NOT_APPROVED,
                message=refusal,
            )

        assert source.canonical_url is not None  # guaranteed by precheck_source

        # -- fetch -------------------------------------------------------
        # Replay the validators from the version we already hold, so an
        # unchanged page costs a 304 and no body rather than a full download
        # plus extraction plus hashing. On a daily refresh of a corpus that
        # mostly does not change, this is the difference between re-reading the
        # site every night and asking it whether we need to.
        validators = await self._stored_validators(source)
        try:
            fetched = await self._fetcher.fetch(source.canonical_url, validators=validators)
        except FetchNotModifiedError:
            # The server confirmed what we hold is current. This is a success
            # and it must not touch the active version, the document or any
            # chunk: there is nothing to replace them with.
            active = await self._versioning.active_version(source)
            await self._runs.finish(
                run,
                status=CrawlStatus.SUCCESS_UNCHANGED,
                http_status=304,
                content_hash=active.content_hash if active else None,
                bytes_fetched=0,
            )
            await self._sources.mark_crawl_attempted(source, succeeded=True)
            logger.info(
                "crawl_not_modified",
                version=active.version_number if active else None,
            )
            return CrawlResult(
                source_id=source_id,
                status=CrawlStatus.SUCCESS_UNCHANGED,
                decision=ChangeDecision.UNCHANGED,
                version_number=active.version_number if active else None,
                content_hash=active.content_hash if active else None,
                http_status=304,
                bytes_fetched=0,
                message="Server returned 304 Not Modified; the indexed version is current.",
            )
        except FetchRefusedError as exc:
            # Policy said no. Retrying cannot change that, so this is a skip,
            # not a failure, and the job completes rather than burning retries.
            # The specific status matters: "approve the source", "the site
            # disallows us" and "the response was unusable" have different
            # remedies, and a single SKIPPED would tell an operator nothing.
            status = _REFUSAL_STATUS.get(exc.code, CrawlStatus.SKIPPED_NOT_APPROVED)
            await self._runs.finish(run, status=status, error_message=exc.reason)
            await self._sources.mark_crawl_attempted(source, succeeded=False)
            logger.info("crawl_skipped", code=exc.code)
            return CrawlResult(source_id=source_id, status=status, message=exc.reason)
        except FetchFailedError as exc:
            # Transport-level. Record it, then re-raise so the job retries —
            # but only if retrying could plausibly help. A 403 or a 404 is a
            # settled answer: burning the retry budget on it would hammer the
            # site for nothing and, in the 403 case, edge towards the evasion
            # we are not willing to do. Those are recorded and left alone.
            await self._runs.finish(
                run,
                status=CrawlStatus.FAILED,
                http_status=exc.status_code,
                error_message=exc.reason,
            )
            await self._sources.mark_crawl_attempted(source, succeeded=False)
            if not exc.retryable:
                await self._session.commit()
                logger.info(
                    "crawl_failed_permanently",
                    code=exc.code,
                    status=exc.status_code,
                )
                return CrawlResult(
                    source_id=source_id,
                    status=CrawlStatus.FAILED,
                    http_status=exc.status_code,
                    message=exc.reason,
                )
            # Commit before re-raising. `JobRunner._run_handler` wraps the
            # handler in a transaction and rolls it back on any exception, so
            # without this the run row we just wrote is discarded along with
            # the failure — and `crawl_runs` ends up empty precisely when an
            # operator most needs it. This table exists to answer "why has
            # this source not updated?", which is unanswerable if the only
            # rows that survive are the successes.
            #
            # Found the hard way: 92 real crawl attempts against AU Bank all
            # returned HTTP 403 and left zero rows here. The status codes had
            # to be recovered from `processing_errors` instead.
            await self._session.commit()
            raise

        # -- render fallback ----------------------------------------------
        # Before harvesting, because a shell page hides its navigation in the
        # same JavaScript that hides its text: rendering first means links are
        # harvested from the fuller document.
        fetched, render_fallback_used = await self._maybe_render(fetched)

        # -- harvest links ------------------------------------------------
        # Done before extraction, because it depends only on the fetched bytes
        # and should still happen for a page whose text extraction later turns
        # out to be empty. This is the only way PDFs enter the inventory at
        # all: AU Bank's sitemap lists no PDF URLs, so a rate card is reachable
        # only from the product page that links it.
        await self._harvest_links(source, fetched)

        # -- extract and hash --------------------------------------------
        extraction = self._extract(fetched)
        if extraction is None:
            message = "Fetched content produced no extractable text."
            await self._runs.finish(
                run,
                status=CrawlStatus.FAILED,
                http_status=fetched.status_code,
                bytes_fetched=fetched.byte_size,
                error_message=message,
            )
            await self._sources.mark_crawl_attempted(source, succeeded=False)
            return CrawlResult(
                source_id=source_id,
                status=CrawlStatus.FAILED,
                http_status=fetched.status_code,
                bytes_fetched=fetched.byte_size,
                message=message,
            )

        content_hash = extraction.content_hash
        title = extraction.title

        # -- change detection --------------------------------------------
        change = await self._versioning.detect_change(source, content_hash)
        if not change.requires_processing:
            await self._runs.finish(
                run,
                status=CrawlStatus.SUCCESS_UNCHANGED,
                http_status=fetched.status_code,
                content_hash=content_hash,
                bytes_fetched=fetched.byte_size,
            )
            await self._sources.mark_crawl_attempted(source, succeeded=True)
            logger.info("crawl_unchanged", version=change.previous_version_number)
            return CrawlResult(
                source_id=source_id,
                status=CrawlStatus.SUCCESS_UNCHANGED,
                decision=change.decision,
                version_number=change.previous_version_number,
                content_hash=content_hash,
                http_status=fetched.status_code,
                bytes_fetched=fetched.byte_size,
                message=change.reason,
            )

        # -- new version --------------------------------------------------
        context = await self._versioning.open_version(
            source,
            change,
            fetched_url=fetched.final_url,
            title=title,
            http_status=fetched.status_code,
            content_type=fetched.content_type,
            byte_size=fetched.byte_size,
            effective_date=extraction.effective_date,
            metadata={
                "etag": fetched.headers.get("etag"),
                "last-modified": fetched.headers.get("last-modified"),
                "redirects": list(fetched.redirects),
                "delivery": "crawl",
                # Recorded so an operator can tell which stored pages depend
                # on the renderer being available. `CrawlRun` has no metadata
                # column, and adding one for a boolean is not worth a
                # migration when this row is written by the same crawl.
                "render_fallback_used": render_fallback_used,
                **extraction.metadata,
            },
        )

        document = await self._store_document(source, fetched, context.version.id, title)
        await self._versioning.attach_document(context, document.id)

        # Same storage the bytes were just written to — see `build_pipeline`.
        pipeline = build_pipeline(self._session, self._settings, storage=self._storage)
        outcome = await pipeline.process(document.id, source.owner_id)

        # A page that extracts to nothing is COMPLETED as far as the pipeline
        # is concerned — nothing failed, there was simply no text. Promoting
        # that over a version that *did* have content would silently replace a
        # fee schedule with an empty one, and a site redesign that breaks
        # extraction looks exactly like this. Refuse, and keep the good
        # version serving until someone looks.
        emptied = (
            outcome.status is ProcessingStatus.COMPLETED
            and outcome.chunks_created == 0
            and context.previous_active_id is not None
        )

        if outcome.status is not ProcessingStatus.COMPLETED or emptied:
            message = (
                "The fetched page produced no indexable text while the current "
                "version has content. Keeping the existing version; this usually "
                "means the page changed shape rather than becoming empty."
                if emptied
                else outcome.message or f"Processing ended as {outcome.status.value}."
            )
            await self._versioning.fail_version(context, message)
            await self._runs.finish(
                run,
                status=CrawlStatus.FAILED,
                http_status=fetched.status_code,
                content_hash=content_hash,
                bytes_fetched=fetched.byte_size,
                source_version_id=context.version.id,
                error_message=message,
            )
            await self._sources.mark_crawl_attempted(source, succeeded=False)
            logger.warning(
                "crawl_version_failed",
                version_number=context.version.version_number,
                status=outcome.status.value,
            )
            return CrawlResult(
                source_id=source_id,
                status=CrawlStatus.FAILED,
                decision=change.decision,
                version_number=context.version.version_number,
                document_id=document.id,
                content_hash=content_hash,
                http_status=fetched.status_code,
                bytes_fetched=fetched.byte_size,
                message=message,
                warnings=outcome.warnings,
            )

        await self._versioning.complete_version(context, source)
        await self._runs.finish(
            run,
            status=CrawlStatus.SUCCESS_CHANGED,
            http_status=fetched.status_code,
            content_hash=content_hash,
            bytes_fetched=fetched.byte_size,
            source_version_id=context.version.id,
        )
        await self._sources.mark_crawl_attempted(source, succeeded=True)

        logger.info(
            "crawl_completed",
            version_number=context.version.version_number,
            decision=change.decision.value,
            chunks=outcome.chunks_created,
            embeddings_reused=outcome.embeddings_reused,
        )
        return CrawlResult(
            source_id=source_id,
            status=CrawlStatus.SUCCESS_CHANGED,
            decision=change.decision,
            version_number=context.version.version_number,
            document_id=document.id,
            content_hash=content_hash,
            http_status=fetched.status_code,
            bytes_fetched=fetched.byte_size,
            chunks_created=outcome.chunks_created,
            embeddings_created=outcome.embeddings_created,
            embeddings_reused=outcome.embeddings_reused,
            message=change.reason,
            warnings=outcome.warnings,
        )

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    async def _harvest_links(self, source: Source, fetched: FetchResult) -> None:
        """Inventory the same-domain links and PDFs on a fetched HTML page.

        Three things this deliberately does not do. It does not fetch anything
        — the rows it writes are candidates, and the allowlist and the approval
        workflow still decide what may be retrieved. It does not approve
        anything. And it does not run past `crawl_max_link_depth`, so a deeply
        linked template cannot walk the crawl away from the pages it was
        pointed at.

        Failures here are logged and swallowed: link harvesting is additive,
        and a malformed page must not fail a crawl whose fetch and extraction
        both succeeded.
        """
        if not fetched.is_html or not fetched.content:
            return

        inventory = await self._inventory_row(source)
        depth = (inventory.discovery_depth if inventory is not None else 0) + 1
        if depth > self._settings.crawl_max_link_depth:
            logger.info("crawl_link_depth_reached", depth=depth)
            return

        try:
            html = fetched.content.decode("utf-8", errors="replace")
            links = extract_links(html, page_url=fetched.final_url)
        except Exception as exc:  # additive step: never fatal to a crawl
            logger.warning("crawl_link_harvest_failed", error=type(exc).__name__)
            return

        if not links:
            return

        # `extract_links` already de-duplicates by canonical URL, so the cap
        # counts distinct documents rather than repeated links to one.
        pdfs = [link for link in links if link.is_pdf]
        cap = self._settings.crawl_max_pdfs_per_page
        if len(pdfs) > cap:
            logger.warning(
                "crawl_pdf_cap_reached",
                url=fetched.final_url,
                found=len(pdfs),
                cap=cap,
            )
            pdfs = pdfs[:cap]
            links = [link for link in links if not link.is_pdf] + pdfs

        report = await sync_links(
            DiscoveredUrlRepository(self._session),
            links,
            owner_id=source.owner_id,
            depth=depth,
        )
        approved = await self._auto_approve_pdfs(source, pdfs)
        logger.info(
            "crawl_links_harvested",
            depth=depth,
            seen=report.seen,
            created=report.created,
            pdfs=report.pdfs,
            auto_approved=approved,
        )

    async def _auto_approve_pdfs(self, source: Source, pdfs: list[DiscoveredLink]) -> int:
        """Register allowlisted PDFs as approved, crawlable sources.

        Off unless `crawl_auto_approve_allowlisted_pdfs` is set — see that
        setting for why the default is the safe one. Even when on, the
        allowlist is re-checked here rather than trusted from discovery: the
        inventory records what was *seen*, and only the allowlist decides what
        may be fetched.

        `crawl_enabled` is set together with approval because a source that is
        approved but not enabled would be registered and then never fetched,
        which is the shape of a silent gap rather than a safe default.
        """
        if not self._settings.crawl_auto_approve_allowlisted_pdfs or not pdfs:
            return 0

        # The fetcher's own allowlist, not a freshly loaded one: this must be
        # the same list that will govern the fetch, or a source could be
        # registered as approved and then refused at crawl time.
        allowlist = self._fetcher.allowlist
        sources = SourceRepository(self._session)
        created = 0
        for link in pdfs:
            canonical = link.canonical_url
            if not allowlist.allows(canonical):
                continue
            if await sources.find_by_url(source.owner_id, canonical) is not None:
                continue
            await sources.create(
                owner_id=source.owner_id,
                title=_title_for_pdf(canonical, link.anchor_text),
                source_type=SourceType.PDF_PUBLICATION,
                canonical_url=canonical,
                approval_status=ApprovalStatus.APPROVED,
                domain=urlsplit(canonical).hostname,
                crawl_enabled=True,
                crawl_frequency_hours=source.crawl_frequency_hours,
            )
            created += 1
        if created:
            logger.info("crawl_pdfs_auto_approved", count=created, found_on=source.canonical_url)
        return created

    async def _inventory_row(self, source: Source) -> DiscoveredUrl | None:
        """The inventory row this source was promoted from, if there is one."""
        if source.canonical_url is None:
            return None
        return await DiscoveredUrlRepository(self._session).find_by_canonical(
            source.owner_id, source.canonical_url
        )

    async def _stored_validators(self, source: Source) -> ConditionalValidators | None:
        """ETag / Last-Modified from the version currently serving, if any.

        Returns None rather than an empty object when there is nothing to send,
        so a first fetch is an ordinary unconditional GET. Only the ACTIVE
        version is consulted: validators from a superseded version describe a
        body we are no longer serving, and sending them could earn a 304 that
        would wrongly confirm the wrong content.
        """
        active = await self._versioning.active_version(source)
        if active is None:
            return None
        validators = ConditionalValidators(
            etag=active.version_metadata.get("etag"),
            last_modified=active.version_metadata.get("last-modified"),
        )
        return validators or None

    def _html_text_length(self, fetched: FetchResult) -> int:
        """Characters of extractable text in an HTML response."""
        from app.services.ingestion.extractors.text import decode_bytes
        from app.services.ingestion.web.html import extract_html

        html, _encoding, _lossy = decode_bytes(fetched.content)
        extraction = extract_html(
            html,
            source_url=fetched.final_url,
            crawled_at=fetched.fetched_at.isoformat(),
        )
        return len(extraction.text.strip())

    async def _maybe_render(self, fetched: FetchResult) -> tuple[FetchResult, bool]:
        """Re-fetch through a headless browser when the HTML is a shell.

        Some pages return HTTP 200 with a near-empty body and fill themselves
        in with JavaScript. To the fetcher that is a success; to the corpus it
        is a blank page. The signal used is the extracted text length, not the
        byte size, because a shell can carry kilobytes of inline script.

        This is a fallback, never the default path: rendering is opt-in via
        `AURA_WEB_RENDER_PROVIDER` and costs a browser launch. When it is not
        configured the thin page is reported and kept as-is — an unrendered
        page is a known gap, whereas a crash here would lose the whole run.

        Returns the result to carry forward and whether rendering was used.
        """
        if not fetched.is_html or not fetched.content:
            return fetched, False
        threshold = self._settings.crawl_min_html_text_chars
        if threshold <= 0:
            return fetched, False
        text_chars = self._html_text_length(fetched)
        if text_chars >= threshold:
            return fetched, False

        available, reason = rendering_available(self._settings)
        if not available:
            logger.warning(
                "crawl.render.unavailable",
                url=fetched.final_url,
                text_chars=text_chars,
                threshold=threshold,
                reason=reason,
            )
            return fetched, False

        try:
            rendered = await render_page(fetched.final_url, self._settings)
        except (RenderUnavailableError, RenderRefusedError, RenderFailedError) as exc:
            logger.warning(
                "crawl.render.failed",
                url=fetched.final_url,
                text_chars=text_chars,
                error=f"{type(exc).__name__}: {exc}",
            )
            return fetched, False

        content = rendered.html.encode("utf-8")
        candidate = replace(
            fetched,
            content=content,
            byte_size=len(content),
            raw_sha256=hashlib.sha256(content).hexdigest(),
        )
        rendered_chars = self._html_text_length(candidate)
        if rendered_chars <= text_chars:
            # Rendering did not help. Keeping the original means the stored
            # bytes still match what an unrendered re-crawl would fetch, so
            # change detection does not flap with the renderer's availability.
            logger.warning(
                "crawl.render.no_improvement",
                url=fetched.final_url,
                text_chars=text_chars,
                rendered_chars=rendered_chars,
            )
            return fetched, False

        logger.info(
            "crawl.render.used",
            url=fetched.final_url,
            text_chars=text_chars,
            rendered_chars=rendered_chars,
            truncated=rendered.truncated,
        )
        return candidate, True

    def _extract(self, fetched: FetchResult) -> ContentFingerprint | None:
        """Fingerprint fetched bytes. Shared with the supplied-file import."""
        return fingerprint_content(
            fetched.content,
            content_type=fetched.content_type,
            source_url=fetched.final_url,
            retrieved_at=fetched.fetched_at,
        )

    async def _store_document(
        self,
        source: Source,
        fetched: FetchResult,
        version_id: uuid.UUID,
        title: str | None,
    ) -> Document:
        """Write the fetched bytes and register the document that holds them."""
        extension = _EXTENSION_BY_TYPE.get(fetched.content_type, ".bin")
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        filename = f"{source.id}-{stamp}{extension}"

        async def _stream() -> AsyncIterator[bytes]:
            yield fetched.content

        stored = await self._storage.write_stream(
            _stream(),
            owner_id=source.owner_id,
            max_bytes=self._settings.crawl_max_response_bytes,
        )

        return await DocumentRepository(self._session).create(
            owner_id=source.owner_id,
            original_filename=filename,
            storage_key=stored.storage_key,
            mime_type=fetched.content_type,
            file_size=stored.size_bytes,
            content_hash=stored.sha256,
            source_id=source.id,
            source_version_id=version_id,
            title=title,
            processing_status=ProcessingStatus.PENDING,
        )
