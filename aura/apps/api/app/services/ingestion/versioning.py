"""Change detection and the version lifecycle (Phase 2 Step 8).

Two responsibilities, kept apart from crawling so both are testable without a
network: *deciding* whether fetched content differs from what is stored, and
*moving* a version through its lifecycle.

What "changed" means
--------------------
Comparison is on `content_fingerprint` of the extracted, normalised text — not
on raw bytes, not on an HTTP header.

* **Raw bytes** change on every fetch for any page carrying a timestamp, a
  CSRF token or a rotating banner. Hashing them would mark the whole corpus
  changed daily and re-embed it for nothing.
* **ETag / Last-Modified** are advisory. Many CMS platforms regenerate them on
  every deploy; some omit them. They are recorded for diagnostics and used as
  a cheap *pre*-check, but never as the authority. A server claiming "not
  modified" when the content did change would silently freeze a fee schedule.

So: headers can let us skip early, but only a content hash can assert equality.

Rollback safety
---------------
`NEW_VERSION` creates a PENDING row. The previous ACTIVE version keeps serving
until `complete_version` promotes the replacement, and if processing fails
`fail_version` marks the new one FAILED and leaves the old one exactly where it
was. There is no code path that mutates an ACTIVE version's content in place.

Section-level reprocessing
--------------------------
AUra does **not** implement section-level incremental updates, and this module
does not claim to. What it does implement — and what is tested — is
*chunk-level vector reuse*: when a page changes, every chunk whose normalised
text is unchanged keeps its existing embedding, and only genuinely new text is
sent to the model (`EmbeddingRepository.find_reusable_vectors`). On a rate card
where one figure moved, that is one chunk embedded instead of forty. The
version row itself is always replaced wholesale.
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models import Source, SourceVersion, VersionStatus
from app.repositories.source_versions import SourceVersionRepository
from app.repositories.sources import SourceRepository

logger = get_logger(__name__)


class ChangeDecision(str, enum.Enum):
    """What a fetch turned out to mean."""

    #: No version has ever been stored for this source.
    FIRST_VERSION = "first_version"
    #: Content hash matches the ACTIVE version. Nothing to do.
    UNCHANGED = "unchanged"
    #: Content differs. A new version is warranted.
    NEW_VERSION = "new_version"
    #: Content matches a version that is not the current one — the page
    #: reverted. Still a new version, flagged so an operator can see it.
    REVERTED = "reverted"


@dataclass(frozen=True, slots=True)
class ChangeResult:
    decision: ChangeDecision
    content_hash: str
    previous_hash: str | None = None
    previous_version_number: int | None = None
    matched_version_number: int | None = None

    @property
    def requires_processing(self) -> bool:
        return self.decision is not ChangeDecision.UNCHANGED

    @property
    def reason(self) -> str:
        """Operator-facing explanation. Never contains page content."""
        if self.decision is ChangeDecision.FIRST_VERSION:
            return "No version stored yet; this is the first."
        if self.decision is ChangeDecision.UNCHANGED:
            return (
                f"Content is identical to version {self.previous_version_number}; "
                "no reprocessing needed."
            )
        if self.decision is ChangeDecision.REVERTED:
            return (
                f"Content matches earlier version {self.matched_version_number}, "
                f"not the current version {self.previous_version_number}. The page "
                "appears to have reverted."
            )
        return (
            f"Content differs from version {self.previous_version_number}; "
            "a new version will be processed."
        )


@dataclass(frozen=True, slots=True)
class VersionContext:
    """A PENDING version plus what it would replace."""

    version: SourceVersion
    change: ChangeResult
    previous_active_id: uuid.UUID | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class VersioningService:
    """Decides what a fetch means and drives the version state machine."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._versions = SourceVersionRepository(session)
        self._sources = SourceRepository(session)

    # ------------------------------------------------------------------ #
    # Detection
    # ------------------------------------------------------------------ #

    async def detect_change(self, source: Source, content_hash: str) -> ChangeResult:
        """Compare a freshly computed content hash against stored versions.

        Reads the ACTIVE version rather than `Source.current_content_hash`.
        The denormalised column is a cache for listings; a decision about
        whether to reprocess should come from the row that actually defines
        what readers see, so a drifted cache cannot cause a missed update.
        """
        active = await self._versions.active_for_source(source.id, source.owner_id)

        if active is None:
            # No ACTIVE version. If earlier attempts exist they all failed, so
            # this is still effectively the first usable version.
            return ChangeResult(decision=ChangeDecision.FIRST_VERSION, content_hash=content_hash)

        if active.content_hash == content_hash:
            return ChangeResult(
                decision=ChangeDecision.UNCHANGED,
                content_hash=content_hash,
                previous_hash=active.content_hash,
                previous_version_number=active.version_number,
            )

        earlier = await self._versions.find_by_hash(source.id, source.owner_id, content_hash)
        if earlier is not None:
            return ChangeResult(
                decision=ChangeDecision.REVERTED,
                content_hash=content_hash,
                previous_hash=active.content_hash,
                previous_version_number=active.version_number,
                matched_version_number=earlier.version_number,
            )

        return ChangeResult(
            decision=ChangeDecision.NEW_VERSION,
            content_hash=content_hash,
            previous_hash=active.content_hash,
            previous_version_number=active.version_number,
        )

    @staticmethod
    def headers_suggest_unchanged(
        stored: dict[str, Any] | None, fetched: dict[str, str] | None
    ) -> bool:
        """Whether ETag/Last-Modified both match what we stored.

        A cheap pre-check only. True here means "probably skip"; it is never
        sufficient on its own, because a server that regenerates or omits these
        headers would otherwise freeze a page forever. Callers that act on this
        must still verify with a content hash before recording UNCHANGED.
        """
        if not stored or not fetched:
            return False
        etag = stored.get("etag")
        if etag and etag == fetched.get("etag"):
            return True
        modified = stored.get("last-modified")
        return bool(modified and modified == fetched.get("last-modified"))

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    async def open_version(
        self,
        source: Source,
        change: ChangeResult,
        *,
        fetched_url: str | None = None,
        title: str | None = None,
        http_status: int | None = None,
        content_type: str | None = None,
        byte_size: int | None = None,
        effective_date: date | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> VersionContext:
        """Create the PENDING row for a change that needs processing.

        Nothing visible changes here. The previous ACTIVE version keeps serving
        until `complete_version` succeeds.
        """
        if not change.requires_processing:
            raise ValueError("open_version called for content that did not change")

        previous = await self._versions.active_for_source(source.id, source.owner_id)
        version = await self._versions.create_pending(
            source_id=source.id,
            owner_id=source.owner_id,
            content_hash=change.content_hash,
            fetched_url=fetched_url,
            title=title,
            http_status=http_status,
            content_type=content_type,
            byte_size=byte_size,
            effective_date=effective_date,
            metadata={
                **(metadata or {}),
                "change_decision": change.decision.value,
                "previous_version_number": change.previous_version_number,
            },
        )
        logger.info(
            "source_version_opened",
            version_number=version.version_number,
            decision=change.decision.value,
        )
        return VersionContext(
            version=version,
            change=change,
            previous_active_id=previous.id if previous else None,
        )

    async def attach_document(self, context: VersionContext, document_id: uuid.UUID) -> None:
        """Bind a stored document to its version."""
        await self._versions.attach_document(context.version, document_id)

    async def complete_version(self, context: VersionContext, source: Source) -> SourceVersion:
        """Promote a processed version and refresh the source's caches."""
        return await self.promote_version(context.version, source)

    async def fail_version(self, context: VersionContext, error: str) -> None:
        """Mark a version failed. The previously ACTIVE version is untouched."""
        await self.abandon_version(
            context.version, error, kept_active=context.previous_active_id is not None
        )

    async def promote_version(self, version: SourceVersion, source: Source) -> SourceVersion:
        """Promote a processed version and refresh the source's caches.

        One transaction: demote the old, promote the new, update the
        denormalised columns. A caller that commits after this cannot leave the
        cache disagreeing with `source_versions`.

        Takes the version rather than a `VersionContext` so a caller that did
        not open it can still finish it. That is the import path: the version
        is opened in the API request and promoted later, in the worker, where
        the context object no longer exists.
        """
        await self._versions.promote(version)
        await self._sources.set_current_version(
            source,
            content_hash=version.content_hash,
            version_number=version.version_number,
        )
        return version

    async def abandon_version(
        self, version: SourceVersion, error: str, *, kept_active: bool = False
    ) -> None:
        """Mark a version failed. The previously ACTIVE version is untouched.

        This is the rollback: there is nothing to undo, because nothing was
        overwritten. The old version never stopped being ACTIVE.
        """
        await self._versions.mark_failed(version, error)
        logger.warning(
            "source_version_failed",
            version_number=version.version_number,
            kept_active=kept_active,
        )

    async def active_version(self, source: Source) -> SourceVersion | None:
        return await self._versions.active_for_source(source.id, source.owner_id)

    async def history(
        self, source: Source, *, limit: int = 50, offset: int = 0
    ) -> list[SourceVersion]:
        versions = await self._versions.list_for_source(
            source.id, source.owner_id, limit=limit, offset=offset
        )
        return list(versions)


def is_live(version: SourceVersion) -> bool:
    """Whether this version is the one readers should see."""
    return version.status is VersionStatus.ACTIVE
