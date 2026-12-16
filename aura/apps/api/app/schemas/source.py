"""Source request/response schemas.

Note what is absent from `SourceCreate`: there is no `owner_id` field. Ownership
is taken from the authenticated user and cannot be expressed by a client.
Combined with `extra="forbid"`, sending one is a 422 rather than something a
reader has to check is ignored downstream.

`approval_status` is also absent from `SourceCreate`. A client cannot
self-approve a source; it is always created PENDING. Approval arrives through
`SourceApprovalUpdate`, which is reachable only from the admin router behind
`require_admin` — a separate schema on a separate route, so an owner-facing
request body can never carry an approval field at all.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import Field, field_validator

from app.db.models import ApprovalStatus, CrawlStatus, SourceType, VersionStatus
from app.schemas.common import AuraModel
from app.services.ingestion.importing import ImportOutcome


class SourceCreate(AuraModel):
    title: Annotated[str, Field(min_length=1, max_length=512)]
    source_type: SourceType = SourceType.OTHER
    canonical_url: Annotated[str | None, Field(max_length=2048)] = None

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned

    @field_validator("canonical_url")
    @classmethod
    def _validate_url(cls, value: str | None) -> str | None:
        """Restrict to http/https.

        Blocks `file://`, `javascript:` and similar. A source URL is rendered
        back to users and may later be fetched by an ingestion worker, so the
        scheme is constrained at the boundary rather than at every point of use.
        """
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        lowered = cleaned.lower()
        if not (lowered.startswith("http://") or lowered.startswith("https://")):
            raise ValueError("canonical_url must be an http(s) URL")
        return cleaned


class SourceRead(AuraModel):
    id: uuid.UUID
    title: str
    source_type: SourceType
    canonical_url: str | None
    approval_status: ApprovalStatus
    #: Whether the scheduler may fetch this source. Separate from approval.
    crawl_enabled: bool
    is_active: bool
    current_version_number: int | None
    last_crawled_at: datetime | None
    last_successful_crawl_at: datetime | None
    created_at: datetime
    updated_at: datetime


class SourceApprovalUpdate(AuraModel):
    """An administrator's approval decision.

    `crawl_enabled` is optional and only consulted when approving. Revoking
    approval always disables the crawl, so passing `crawl_enabled=True` with a
    rejection is ignored rather than honoured — see
    `SourceRepository.set_approval`.
    """

    approval_status: ApprovalStatus
    crawl_enabled: bool | None = None
    #: Free-text operator note recorded in the log, never shown to the owner.
    reason: Annotated[str | None, Field(max_length=1024)] = None

    @field_validator("approval_status")
    @classmethod
    def _reject_pending(cls, value: ApprovalStatus) -> ApprovalStatus:
        """PENDING is the initial state, not a decision.

        Allowing it would let an administrator move a source backwards into a
        state that reads as "nobody has looked at this yet", erasing the record
        that somebody did.
        """
        if value is ApprovalStatus.PENDING:
            raise ValueError(
                "approval_status must be a decision (approved or rejected); "
                "pending is the initial state and cannot be set"
            )
        return value


class SourceVersionRead(AuraModel):
    """One fetched version of a source.

    `storage_path` and any local filesystem detail are deliberately absent.
    """

    id: uuid.UUID
    source_id: uuid.UUID
    version_number: int
    status: VersionStatus
    content_hash: str
    document_id: uuid.UUID | None
    fetched_url: str | None
    title: str | None
    http_status: int | None
    content_type: str | None
    byte_size: int | None
    effective_date: date | None
    fetched_at: datetime
    activated_at: datetime | None
    superseded_at: datetime | None
    error_message: str | None


class CrawlRunRead(AuraModel):
    """One crawl attempt. Reported whether it succeeded, skipped or failed."""

    id: uuid.UUID
    source_id: uuid.UUID
    job_id: uuid.UUID | None
    source_version_id: uuid.UUID | None
    status: CrawlStatus
    http_status: int | None
    content_hash: str | None
    bytes_fetched: int | None
    duration_ms: int | None
    error_message: str | None
    started_at: datetime
    finished_at: datetime | None


class SourceImportResponse(AuraModel):
    """Result of importing an officially supplied document.

    `outcome` is deliberately not a bare boolean. "A new version is queued",
    "the file is identical to what is already live" and "the file yielded no
    text" are three different answers, and an operator importing a pack of
    PDFs needs to tell them apart without reading logs.

    There is no `indexed` field here, and no "active" status. At the moment
    this response is produced the version is PENDING and the work is queued;
    claiming otherwise would be reporting success from a queued job. Poll
    `GET /documents/{document_id}/status` and `GET /sources/{id}/versions`.
    """

    source_id: uuid.UUID
    outcome: ImportOutcome
    message: str
    version_number: int | None = None
    version_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    content_hash: str | None = None
    job_id: uuid.UUID | None = None
    queued: bool = False
    #: Only populated when dispatch failed. A successful enqueue says nothing.
    queue_detail: str | None = None
    effective_date: date | None = None
    replaces_version: int | None = None
