"""Schemas for the crawl control plane.

These are read models for operators. Two things are deliberately absent:

* **No page content.** An inventory row carries a URL, a verdict and timing.
  The content lives in documents and chunks, behind the normal retrieval path.
* **No way to set identity or ownership.** Every write here is scoped by the
  administrator's verified token; nothing in a request body can name a tenant.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import (
    ChangeCategory,
    ChangeProcessingStatus,
    RefreshRunStatus,
    RefreshTrigger,
    UrlContentKind,
    UrlInclusion,
)
from app.schemas.common import AuraModel

#: A refresh touching more than this in one request is almost certainly a
#: mistake, and the run itself is bounded by `crawl_refresh_max_urls` anyway.
MAX_SELECTED_URLS = 500


class DiscoveredUrlRead(BaseModel):
    """One inventory row."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_url: str
    final_url: str | None
    canonical_url: str
    discovery_method: str
    discovered_from_url: str | None
    page_category: str | None
    content_kind: UrlContentKind
    inclusion: UrlInclusion
    inclusion_reason: str | None
    exclusion_class: str | None
    exclusion_reason: str | None
    priority: int
    http_status: int | None
    content_type: str | None
    content_hash: str | None
    first_discovered_at: datetime
    last_discovered_at: datetime
    last_crawl_attempt_at: datetime | None
    last_successful_crawl_at: datetime | None
    failure_reason: str | None
    failure_count: int
    #: Null until an administrator registers and approves this URL. The join
    #: between "a URL exists" and "AUra may read it".
    source_id: uuid.UUID | None


class RefreshRunRead(BaseModel):
    """One batch refresh and its observed counts."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    trigger: RefreshTrigger
    status: RefreshRunStatus
    triggered_by: str | None
    started_at: datetime
    finished_at: datetime | None
    heartbeat_at: datetime
    urls_discovered: int
    urls_eligible: int
    urls_crawled: int
    urls_changed: int
    urls_unchanged: int
    urls_failed: int
    documents_indexed: int
    pdfs_discovered: int
    pdfs_indexed: int
    failure_summary: str | None


class ContentChangeRead(BaseModel):
    """One detected difference between two versions."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_id: uuid.UUID
    refresh_run_id: uuid.UUID | None
    previous_version_id: uuid.UUID | None
    new_version_id: uuid.UUID | None
    category: ChangeCategory
    affects_retrieval: bool
    processing_status: ChangeProcessingStatus
    detected_at: datetime
    details: dict[str, object]


class CorpusOverview(BaseModel):
    """The dashboard's headline figures.

    Every field is read from the database at request time. None of it is
    configured, cached or defaulted — a hardcoded number here would be
    indistinguishable from a working pipeline until someone checked.
    """

    discovered: int
    relevant: int
    excluded: int
    pending: int
    approved_sources: int
    #: Relevant URLs that no approved source covers yet. The gap between "we
    #: want this page" and "we are allowed to fetch it", and the number that
    #: explains a refresh crawling far fewer pages than the inventory holds.
    awaiting_approval: int
    crawled: int
    indexed_documents: int
    pdfs_discovered: int
    pdfs_indexed: int
    failed: int

    last_successful_refresh_at: datetime | None
    next_scheduled_refresh_at: datetime | None
    refresh_interval_hours: int
    running_refresh: RefreshRunRead | None

    #: Exclusion class -> count. The half of the inventory that is otherwise
    #: invisible, and the first thing an operator asks about.
    exclusion_breakdown: dict[str, int]
    category_breakdown: dict[str, int]
    #: HTTP status -> count, over URLs that are currently failing. Separates
    #: "the sitemap lists pages that are gone" (404) from "the site is
    #: refusing this crawler" (403), which need different operator action.
    #: `no_response` covers transport failures that never got a status.
    failure_breakdown: dict[str, int]
    #: Approved sources whose last successful crawl is older than the refresh
    #: interval, or that have never been crawled at all.
    stale_sources: int


class RefreshRequest(AuraModel):
    """Ask for a refresh.

    An empty `url_ids` means a full refresh. The tenant is never named here;
    it comes from the administrator's verified token.
    """

    url_ids: Annotated[list[uuid.UUID], Field(max_length=MAX_SELECTED_URLS)] = Field(
        default_factory=list
    )
    #: Re-read the sitemaps before crawling. Off for a selected refresh, where
    #: the operator has already chosen the targets.
    discover: bool = True


class RefreshAccepted(BaseModel):
    """What happened to a refresh request."""

    dispatched: bool
    #: Set when the request was refused because a run is already in flight.
    already_running: bool = False
    running_run_id: uuid.UUID | None = None
    detail: str


class RetryRequest(AuraModel):
    """Clear failure counters so URLs become eligible again."""

    url_ids: Annotated[list[uuid.UUID], Field(max_length=MAX_SELECTED_URLS)] = Field(
        default_factory=list
    )
    #: Reset every failed URL instead of a named list.
    all_failed: bool = False


class RetryResult(BaseModel):
    reset: int
    detail: str
