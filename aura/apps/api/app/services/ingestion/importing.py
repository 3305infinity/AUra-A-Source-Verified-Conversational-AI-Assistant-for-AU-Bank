"""Importing an officially supplied document as a source version.

AUra's normal route to content is `crawl.py`: fetch an approved URL, version
what came back, process it. This module is the second route, for content the
bank hands over directly — a PDF pack, a saved-page HTML export, an approved
data feed — rather than content AUra pulls off the public site.

The two routes converge deliberately. An import reuses `precheck_source`,
`fingerprint_content`, `VersioningService` and the ordinary document pipeline,
so a supplied file and a crawled page produce the *same* content hash, land in
the *same* version history, and are promoted by the *same* rules. If they had
separate implementations, the identical fee schedule arriving by both routes
would open two version lineages for one document.

What is deliberately **not** shared:

* **The allowlist.** It constrains what AUra may *fetch*. An import performs no
  fetch, so there is nothing for it to constrain. The gate that remains is
  approval: `precheck_source` refuses a source that is not APPROVED, so an
  operator cannot route content around review by handing over a file instead.
  That is also why the endpoint is administrator-only — see `routes/admin.py`.
* **`CrawlRun` rows.** A crawl run means "AUra fetched this URL and here is
  what the server said". Writing those rows for a file delivered by email
  would put invented HTTP outcomes into crawl statistics. The record of an
  import is its `SourceVersion` (whose metadata carries the full provenance)
  and its `IngestionJob`.
* **`crawl_enabled`.** That flag pauses the *scheduler*. An import is an
  explicit, authenticated, administrator-initiated act, so it is not something
  the pause is protecting against — which matters right now, because every AU
  Bank source is approved with crawling paused.

Supplied bytes are untrusted exactly as crawled bytes are. "Official" describes
where the file came from, not what is inside it: it is stored, validated by
magic bytes, parsed and never executed, and its chunks carry `untrusted: True`.

Nothing here reports success from a queued job. An import returns
`VERSIONED` — meaning a PENDING version exists and work is queued — and the
version only becomes ACTIVE after the pipeline has actually produced chunks
and embeddings. See `JobRunner._do_document_ingest`.
"""

from __future__ import annotations

import asyncio
import enum
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import ProcessingStatus, Source
from app.repositories.documents import DocumentRepository
from app.services.ingestion.crawl import fingerprint_content, precheck_source
from app.services.ingestion.jobs.base import JobQueue
from app.services.ingestion.jobs.submission import submit_document_ingest
from app.services.ingestion.versioning import VersioningService
from app.services.storage.local import LocalStorage, StoredObject
from app.services.upload_validation import ValidatedUpload

logger = get_logger(__name__)


class DeliveryMethod(str, enum.Enum):
    """How a supplied document reached us.

    Recorded per version because it changes how much the content can be
    trusted to be current: a dated PDF pack is a snapshot, whereas a feed
    export is whatever the system held at export time.
    """

    PDF_PACKAGE = "pdf_package"
    HTML_EXPORT = "html_export"
    DATA_FEED = "data_feed"


class ImportOutcome(str, enum.Enum):
    """What an import attempt did.

    `UNCHANGED` is a success, not a failure: the supplied file is byte- or
    text-identical to what is already ACTIVE, so creating a version would add
    a duplicate document and re-embed content that has not moved.
    """

    VERSIONED = "versioned"
    UNCHANGED = "unchanged"
    REFUSED = "refused"
    UNUSABLE = "unusable"


@dataclass(frozen=True, slots=True)
class SuppliedProvenance:
    """What an operator asserts about where a file came from.

    `retrieved_at` is the date the *bank* produced or handed over the content,
    which is not the date we imported it and is frequently weeks earlier. Both
    are kept: this one on the version, the import timestamp in its metadata.
    """

    supplied_by: str
    delivery_method: DeliveryMethod
    retrieved_at: datetime
    supply_reference: str | None = None
    effective_date: date | None = None
    origin_url: str | None = None

    def as_metadata(self) -> dict[str, Any]:
        return {
            "delivery": "import",
            "delivery_method": self.delivery_method.value,
            "supplied_by": self.supplied_by,
            "supply_reference": self.supply_reference,
            "retrieved_at": self.retrieved_at.isoformat(),
            "imported_at": datetime.now(UTC).isoformat(),
            "operator_effective_date": (
                self.effective_date.isoformat() if self.effective_date else None
            ),
        }


@dataclass(frozen=True, slots=True)
class ImportResult:
    source_id: uuid.UUID
    outcome: ImportOutcome
    message: str
    version_number: int | None = None
    version_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    content_hash: str | None = None
    job_id: uuid.UUID | None = None
    queued: bool = False
    queue_detail: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def stored_blob_is_wanted(self) -> bool:
        """Whether the caller should keep the blob it wrote.

        Only a VERSIONED import has a document row pointing at the blob.
        Every other outcome must leave storage as it found it.
        """
        return self.outcome is ImportOutcome.VERSIONED


class SuppliedDocumentImporter:
    """Turns an already-stored, already-validated blob into a source version.

    Storage and upload validation stay with the caller on purpose: the upload
    route's stream-then-verify-magic-bytes sequence is the audited one, and a
    second copy of it here would be a second thing to get wrong.
    """

    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        storage: LocalStorage,
    ) -> None:
        self._session = session
        self._settings = settings
        self._storage = storage
        self._versioning = VersioningService(session)

    async def import_document(
        self,
        source: Source,
        *,
        stored: StoredObject,
        validated: ValidatedUpload,
        provenance: SuppliedProvenance,
        queue: JobQueue,
    ) -> ImportResult:
        refusal = precheck_source(source)
        if refusal is not None:
            logger.info("import_refused", source_id=str(source.id))
            return ImportResult(source_id=source.id, outcome=ImportOutcome.REFUSED, message=refusal)

        assert source.canonical_url is not None  # guaranteed by precheck_source
        origin_url = provenance.origin_url or source.canonical_url

        content = await asyncio.to_thread(self._storage.open_path(stored.storage_key).read_bytes)
        fingerprint = fingerprint_content(
            content,
            content_type=validated.effective_mime,
            source_url=origin_url,
            retrieved_at=provenance.retrieved_at,
        )
        # Release the copy before the pipeline runs; the bytes are on disk.
        del content

        if fingerprint is None:
            return ImportResult(
                source_id=source.id,
                outcome=ImportOutcome.UNUSABLE,
                message="The supplied file produced no extractable text.",
            )

        change = await self._versioning.detect_change(source, fingerprint.content_hash)
        if not change.requires_processing:
            logger.info(
                "import_unchanged",
                source_id=str(source.id),
                version=change.previous_version_number,
            )
            return ImportResult(
                source_id=source.id,
                outcome=ImportOutcome.UNCHANGED,
                message=change.reason,
                version_number=change.previous_version_number,
                content_hash=fingerprint.content_hash,
            )

        # An operator-stated effective date wins over a parsed one: they are
        # reading the covering note, the parser is guessing from page text.
        effective_date = provenance.effective_date or fingerprint.effective_date

        context = await self._versioning.open_version(
            source,
            change,
            fetched_url=origin_url,
            title=fingerprint.title,
            # No HTTP exchange happened. Recording 200 here would be inventing
            # a response from a server we never contacted.
            http_status=None,
            content_type=validated.effective_mime,
            byte_size=stored.size_bytes,
            effective_date=effective_date,
            metadata={**provenance.as_metadata(), **fingerprint.metadata},
        )

        document = await DocumentRepository(self._session).create(
            owner_id=source.owner_id,
            original_filename=validated.original_filename,
            storage_key=stored.storage_key,
            mime_type=validated.effective_mime,
            file_size=stored.size_bytes,
            content_hash=stored.sha256,
            source_id=source.id,
            source_version_id=context.version.id,
            title=fingerprint.title,
            processing_status=ProcessingStatus.PENDING,
        )
        await self._versioning.attach_document(context, document.id)

        # Commits, then dispatches. The version is PENDING and the previous
        # ACTIVE one keeps serving until the worker promotes this.
        submission = await submit_document_ingest(
            session=self._session,
            queue=queue,
            settings=self._settings,
            document=document,
            owner_id=source.owner_id,
        )

        logger.info(
            "import_versioned",
            source_id=str(source.id),
            version_number=context.version.version_number,
            delivery_method=provenance.delivery_method.value,
            queued=submission.queued,
        )
        return ImportResult(
            source_id=source.id,
            outcome=ImportOutcome.VERSIONED,
            message=(
                "A new version was opened and queued for processing. It becomes "
                "active only after chunks and embeddings have been produced."
            ),
            version_number=context.version.version_number,
            version_id=context.version.id,
            document_id=document.id,
            content_hash=fingerprint.content_hash,
            job_id=submission.job.id,
            queued=submission.queued,
            queue_detail=None if submission.queued else submission.outcome.reason,
            metadata={
                "change_decision": change.decision.value,
                "effective_date": effective_date.isoformat() if effective_date else None,
                "replaces_version": change.previous_version_number,
            },
        )
