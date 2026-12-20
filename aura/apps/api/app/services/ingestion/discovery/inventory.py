"""Turning discovered URLs into inventory rows.

Discovery writes to `discovered_urls` and to nothing else. It never registers a
source, never approves one and never fetches a page — a URL appearing here is a
statement that the URL *exists*, not permission to read it. Keeping that line
sharp is what makes the five populations in the ingestion report meaningful.

Re-running a discovery pass is safe and expected: classification rules change,
sitemaps change, and a second pass must converge rather than duplicate. The
upsert is keyed on the canonical URL, so the same page discovered through the
sitemap and again through a link on another page is one row with one history.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from app.core.logging import get_logger
from app.db.models import UrlContentKind, UrlInclusion
from app.repositories.inventory import DiscoveredUrlRepository
from app.services.ingestion.discovery.classify import classify_url
from app.services.ingestion.discovery.links import DiscoveredLink
from app.services.ingestion.discovery.search import SearchHit
from app.services.ingestion.discovery.sitemap import SitemapEntry, read_local, walk_sitemaps
from app.services.ingestion.web.urls import InvalidURLError, canonicalize_url

logger = get_logger(__name__)

__all__ = [
    "DiscoveryReport",
    "sync_links",
    "sync_search_hits",
    "sync_sitemap_entries",
    "sync_sitemaps_from_disk",
]


@dataclass(slots=True)
class DiscoveryReport:
    """What one discovery pass saw.

    `seen` is every URL offered, including ones rejected before classification
    (a malformed `<loc>`, a duplicate). The counts reconcile:
    `seen == created + updated + invalid`.
    """

    seen: int = 0
    created: int = 0
    updated: int = 0
    included: int = 0
    excluded: int = 0
    pdfs: int = 0
    invalid: int = 0
    #: Exclusion class -> count, so "why was most of the site dropped?" is
    #: answerable without a second query.
    exclusion_counts: dict[str, int] = field(default_factory=dict)
    category_counts: dict[str, int] = field(default_factory=dict)

    def merge(self, other: DiscoveryReport) -> DiscoveryReport:
        """Fold another pass's counts into this one.

        Discovery runs once per source — sitemap, then search — and an operator
        wants one set of totals for the run, not one per source. Counts add;
        the two breakdown dictionaries add key by key.
        """
        self.seen += other.seen
        self.created += other.created
        self.updated += other.updated
        self.included += other.included
        self.excluded += other.excluded
        self.pdfs += other.pdfs
        self.invalid += other.invalid
        for name, count in other.exclusion_counts.items():
            self.exclusion_counts[name] = self.exclusion_counts.get(name, 0) + count
        for name, count in other.category_counts.items():
            self.category_counts[name] = self.category_counts.get(name, 0) + count
        return self

    def _note_exclusion(self, name: str) -> None:
        self.exclusion_counts[name] = self.exclusion_counts.get(name, 0) + 1

    def _note_category(self, name: str) -> None:
        self.category_counts[name] = self.category_counts.get(name, 0) + 1


async def _record(
    repository: DiscoveredUrlRepository,
    report: DiscoveryReport,
    *,
    owner_id: uuid.UUID,
    url: str,
    discovery_method: str,
    discovered_from_url: str | None = None,
    discovery_depth: int = 0,
    is_pdf: bool | None = None,
) -> None:
    """Classify one URL and write it to the inventory."""
    report.seen += 1

    try:
        canonical = canonicalize_url(url)
    except InvalidURLError as exc:
        # Not silently discarded: it is counted and logged. It cannot be
        # stored, because a row needs a canonical URL to be keyed on.
        report.invalid += 1
        logger.warning("discovery_invalid_url", reason=str(exc), method=discovery_method)
        return

    verdict = classify_url(canonical.url, is_pdf=is_pdf)
    pdf = is_pdf if is_pdf is not None else canonical.path.lower().endswith(".pdf")
    kind = UrlContentKind.PDF if pdf else UrlContentKind.HTML

    _row, created = await repository.upsert(
        owner_id=owner_id,
        canonical_url=canonical.url,
        original_url=url,
        discovery_method=discovery_method,
        discovered_from_url=discovered_from_url,
        discovery_depth=discovery_depth,
        page_category=verdict.category,
        content_kind=kind,
        inclusion=UrlInclusion.INCLUDED if verdict.included else UrlInclusion.EXCLUDED,
        inclusion_reason=verdict.reason,
        exclusion_class=verdict.exclusion_class,
        exclusion_reason=verdict.exclusion_reason,
        priority=verdict.priority,
    )

    if created:
        report.created += 1
    else:
        report.updated += 1
    if pdf:
        report.pdfs += 1
    if verdict.included:
        report.included += 1
        report._note_category(verdict.category or "uncategorised")
    else:
        report.excluded += 1
        report._note_exclusion(verdict.exclusion_class or "unspecified")


async def sync_sitemap_entries(
    repository: DiscoveredUrlRepository,
    entries: Iterable[SitemapEntry],
    *,
    owner_id: uuid.UUID,
) -> DiscoveryReport:
    """Write sitemap entries into the inventory."""
    report = DiscoveryReport()
    for entry in entries:
        await _record(
            repository,
            report,
            owner_id=owner_id,
            url=entry.loc,
            discovery_method="sitemap",
        )
    return report


async def sync_sitemaps_from_disk(
    repository: DiscoveredUrlRepository,
    *,
    owner_id: uuid.UUID,
    directory: Path,
    roots: Sequence[str],
) -> DiscoveryReport:
    """Walk sitemaps already captured on disk and inventory every URL.

    Reading from disk rather than the network is not a shortcut: the sitemap
    is behind the same edge protection as the rest of the site, so a captured
    copy is the only form in which it is currently readable. The copy's
    provenance is recorded in the operator documentation, not inferred here.
    """
    entries = walk_sitemaps(roots, read=read_local(directory))
    return await sync_sitemap_entries(repository, entries, owner_id=owner_id)


async def sync_search_hits(
    repository: DiscoveredUrlRepository,
    hits: Iterable[SearchHit],
    *,
    owner_id: uuid.UUID,
) -> DiscoveryReport:
    """Write URLs returned by a licensed search API into the inventory.

    These rows are candidates like any other: they carry `discovery_method`
    `"search"` so an operator can see exactly which URLs only a search engine
    knew about, and they are classified, allowlisted and approved through the
    same path as a sitemap entry. A search hit is never evidence, and the hit's
    snippet is not stored at all — see `discovery/search.py`.
    """
    report = DiscoveryReport()
    for hit in hits:
        await _record(
            repository,
            report,
            owner_id=owner_id,
            url=hit.url,
            discovery_method="search",
        )
    return report


async def sync_links(
    repository: DiscoveredUrlRepository,
    links: Iterable[DiscoveredLink],
    *,
    owner_id: uuid.UUID,
    depth: int = 1,
) -> DiscoveryReport:
    """Write links found on a crawled page into the inventory.

    This is how PDFs enter the corpus at all: AU Bank's sitemap contains no
    PDF URLs, so a rate card published as a PDF is only ever reachable from
    the product page that links it.
    """
    report = DiscoveryReport()
    for link in links:
        await _record(
            repository,
            report,
            owner_id=owner_id,
            url=link.url,
            discovery_method="page-link",
            discovered_from_url=link.found_on,
            discovery_depth=depth,
            is_pdf=link.is_pdf,
        )
    return report
