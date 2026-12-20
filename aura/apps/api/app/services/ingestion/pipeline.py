"""Ingestion pipeline: extract → normalise → chunk → embed → persist.

Runs inside a Celery worker as of Phase 2. `process` still takes a document ID
and does all its work behind one call — that shape is what made moving it onto
a worker a change of caller rather than a rewrite.

Status handling is the part that matters. A document that could not be read
because a capability is switched off lands in `PROVIDER_UNAVAILABLE`, not
`FAILED` — it is re-processable once OCR or ASR is enabled, and conflating the
two was a Phase 0 finding.

Every path records an accurate terminal status. There is no equivalent of
Cook_GPT's `"Processed file "` (SEC-18), where a swallowed exception produced a
success-sounding message.

Idempotency (Phase 2)
---------------------
`process` deletes the document's existing chunks and embeddings before writing
new ones. Re-running after a partial failure therefore converges on the same
state instead of appending a second set of chunks — which matters because a
late-acknowledging broker *will* redeliver a message eventually.

Incremental embedding (Phase 2 Step 8)
--------------------------------------
Before deleting, the pipeline collects vectors for chunk texts that already
exist elsewhere in this tenant under the same model and revision. Unchanged
sections of a re-crawled page keep their vectors; only genuinely new text is
sent to the model. On a page where one fee changed, that is the difference
between embedding 1 chunk and embedding 40.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import Chunk as ChunkModel
from app.db.models import Document, Embedding, ProcessingStatus, Source
from app.repositories.documents import (
    ChunkRepository,
    DocumentRepository,
    EmbeddingRepository,
)
from app.services.embeddings.base import EmbeddingError, EmbeddingProvider
from app.services.ingestion.base import ExtractionResult, ExtractionStatus, Extractor
from app.services.ingestion.chrome import strip_page_chrome
from app.services.ingestion.chunking import Chunk, ChunkingConfig, chunk_extraction
from app.services.ingestion.extractors.html_document import HTMLDocumentExtractor
from app.services.ingestion.registry import ExtractorRegistry
from app.services.storage import StorageBackend, build_storage

logger = get_logger(__name__)


def _without_page_chrome(extraction: ExtractionResult) -> ExtractionResult:
    """Strip repeated nav/header/footer lines from an extraction's segments.

    Provenance is preserved: each segment keeps its page number and section
    title, and only its text changes. Segments emptied by the strip are
    dropped, because a page that was nothing but furniture has nothing left
    to cite.

    A no-op when the result has too few segments to measure repetition, and
    a no-op when nothing was removed -- in which case the original object is
    returned unchanged rather than copied.
    """
    if len(extraction.segments) < 2:
        return extraction

    cleaned_texts = strip_page_chrome([segment.text for segment in extraction.segments])
    if cleaned_texts == [segment.text for segment in extraction.segments]:
        return extraction

    segments = tuple(
        replace(segment, text=text)
        for segment, text in zip(extraction.segments, cleaned_texts, strict=True)
        if text.strip()
    )
    return replace(extraction, segments=segments)


@dataclass(frozen=True, slots=True)
class IngestionOutcome:
    document_id: uuid.UUID
    status: ProcessingStatus
    chunks_created: int = 0
    embeddings_created: int = 0
    #: Vectors carried forward from identical pre-existing chunk text.
    embeddings_reused: int = 0
    warnings: tuple[str, ...] = ()
    message: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)


class IngestionPipeline:
    def __init__(
        self,
        *,
        session: AsyncSession,
        storage: StorageBackend,
        registry: ExtractorRegistry,
        embedder: EmbeddingProvider,
        settings: Settings,
    ) -> None:
        self._session = session
        self._storage = storage
        self._registry = registry
        self._embedder = embedder
        self._settings = settings
        self._chunk_config = ChunkingConfig(
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
            min_chunk_chars=settings.chunk_min_chars,
        )

    async def process(self, document_id: uuid.UUID, owner_id: uuid.UUID) -> IngestionOutcome:
        """Process one document end to end.

        Scoped by `owner_id` like every other data path — the pipeline cannot
        be pointed at another tenant's document.
        """
        documents = DocumentRepository(self._session)
        document = await documents.get_for_owner(document_id, owner_id)
        if document is None:
            raise ValueError("document not found for this owner")

        await documents.set_status(document, ProcessingStatus.EXTRACTING)

        # Resolved with an explicit query rather than a lazy relationship load:
        # this session is async, and a lazy load here would raise.
        source_url = await self._source_url(document)

        extraction = self._extract(document, source_url=source_url)
        warnings = tuple(w.message for w in extraction.warnings)

        if extraction.status is ExtractionStatus.PROVIDER_UNAVAILABLE:
            await documents.set_status(
                document,
                ProcessingStatus.PROVIDER_UNAVAILABLE,
                error=extraction.error_message,
            )
            return IngestionOutcome(
                document_id=document_id,
                status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                warnings=warnings,
                message=extraction.error_message,
                metadata=dict(extraction.metadata),
            )

        if extraction.status is ExtractionStatus.FAILED:
            await documents.set_status(
                document, ProcessingStatus.FAILED, error=extraction.error_message
            )
            return IngestionOutcome(
                document_id=document_id,
                status=ProcessingStatus.FAILED,
                warnings=warnings,
                message=extraction.error_message,
                metadata=dict(extraction.metadata),
            )

        # Title discovered during extraction (PDF metadata, HTML <title>).
        # Recorded on the document so provenance survives into every chunk.
        discovered_title = extraction.metadata.get("title")
        if isinstance(discovered_title, str) and discovered_title.strip() and not document.title:
            document.title = discovered_title.strip()[:512]

        if extraction.status is ExtractionStatus.EMPTY or not extraction.segments:
            # Readable, genuinely no text. COMPLETED with zero chunks is the
            # honest outcome: nothing failed, there is simply nothing to index.
            message = extraction.error_message or "No text content was found."
            await self._clear_previous(document_id, owner_id)
            await documents.set_status(document, ProcessingStatus.COMPLETED, error=message)
            return IngestionOutcome(
                document_id=document_id,
                status=ProcessingStatus.COMPLETED,
                warnings=warnings,
                message=message,
                metadata=dict(extraction.metadata),
            )

        # --- chunk -------------------------------------------------------
        await documents.set_status(document, ProcessingStatus.CHUNKING)
        # Drop the masthead and footer before chunking. A printed web page
        # repeats them on every page, and left in they become retrievable
        # chunks that share a word with any banking question -- the first
        # real import produced six identical "Research Investor Abo us"
        # chunks out of seventeen. Detected by repetition across this
        # document's own pages; no site's strings appear in the code.
        extraction = _without_page_chrome(extraction)
        chunks = chunk_extraction(extraction, self._chunk_config)
        if not chunks:
            await self._clear_previous(document_id, owner_id)
            await documents.set_status(
                document,
                ProcessingStatus.COMPLETED,
                error="Extracted text produced no chunks.",
            )
            return IngestionOutcome(
                document_id=document_id,
                status=ProcessingStatus.COMPLETED,
                warnings=warnings,
                message="Extracted text produced no chunks.",
                metadata=dict(extraction.metadata),
            )

        # --- embed -------------------------------------------------------
        await documents.set_status(document, ProcessingStatus.EMBEDDING)
        hashes = [chunk.content_hash for chunk in chunks]

        # Collected BEFORE the delete below, because deleting this document's
        # chunks cascades away its own embeddings.
        reusable = await EmbeddingRepository(self._session).find_reusable_vectors(
            owner_id=owner_id,
            content_hashes=hashes,
            model_name=self._embedder.model_name,
            model_revision=self._embedder.model_revision,
            exclude_document_id=document_id,
        )

        to_embed = [chunk for chunk in chunks if chunk.content_hash not in reusable]
        generated: dict[str, list[float]] = {}

        if to_embed:
            try:
                result = self._embedder.embed_documents([c.content for c in to_embed])
            except EmbeddingError as exc:
                # Nothing is written in this case. Storing chunks without
                # vectors would leave rows that look indexed but can never be
                # retrieved; the document stays FAILED and fully reprocessable.
                await documents.set_status(
                    document,
                    ProcessingStatus.FAILED,
                    error=f"Embedding generation failed: {exc}",
                )
                return IngestionOutcome(
                    document_id=document_id,
                    status=ProcessingStatus.FAILED,
                    warnings=warnings,
                    message=f"Embedding generation failed: {exc}",
                    metadata=dict(extraction.metadata),
                )
            for chunk, vector in zip(to_embed, result.vectors, strict=True):
                generated[chunk.content_hash] = list(vector)
            model_name = result.model_name
            model_revision = result.model_revision
            dimension = result.dimension
            normalized = result.normalized
        else:
            # Everything was reused. Take the identity from the provider — the
            # lookup filtered on exactly this name and revision, so the reused
            # vectors came from it.
            model_name = self._embedder.model_name
            model_revision = self._embedder.model_revision
            dimension = self._embedder.dimension
            normalized = self._embedder.normalized

        # --- persist ------------------------------------------------------
        # Replace, never append. Idempotent under redelivery.
        await self._clear_previous(document_id, owner_id)

        chunk_models = [
            ChunkModel(
                document_id=document.id,
                owner_id=owner_id,
                chunk_index=chunk.index,
                content=chunk.content,
                content_hash=chunk.content_hash,
                page_number=chunk.page_number,
                section_title=chunk.section_title,
                start_time_seconds=chunk.start_time_seconds,
                end_time_seconds=chunk.end_time_seconds,
                extraction_method=chunk.extraction_method,
                language=chunk.language,
                chunk_metadata=self._chunk_metadata(document, extraction, chunk),
            )
            for chunk in chunks
        ]
        await ChunkRepository(self._session).bulk_create(chunk_models)

        embeddings = [
            Embedding(
                chunk_id=model.id,
                owner_id=owner_id,
                model_name=model_name,
                model_revision=model_revision,
                dimension=dimension,
                normalized=normalized,
                vector=generated.get(chunk.content_hash) or reusable[chunk.content_hash],
            )
            for model, chunk in zip(chunk_models, chunks, strict=True)
        ]
        await EmbeddingRepository(self._session).bulk_create(embeddings)

        await documents.set_status(document, ProcessingStatus.COMPLETED)
        reused_count = len(chunks) - len(to_embed)
        logger.info(
            "document_processed",
            document_id=str(document_id),
            chunks=len(chunk_models),
            embeddings_generated=len(to_embed),
            embeddings_reused=reused_count,
            warnings=len(warnings),
        )
        return IngestionOutcome(
            document_id=document_id,
            status=ProcessingStatus.COMPLETED,
            chunks_created=len(chunk_models),
            embeddings_created=len(to_embed),
            embeddings_reused=reused_count,
            warnings=warnings,
            metadata=dict(extraction.metadata),
        )

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    async def _clear_previous(self, document_id: uuid.UUID, owner_id: uuid.UUID) -> None:
        removed_embeddings, removed_chunks = await ChunkRepository(
            self._session
        ).delete_for_document(document_id, owner_id)
        if removed_chunks or removed_embeddings:
            logger.info(
                "previous_output_cleared",
                document_id=str(document_id),
                chunks=removed_chunks,
                embeddings=removed_embeddings,
            )

    @staticmethod
    def _chunk_metadata(
        document: Document, extraction: ExtractionResult, chunk: Chunk
    ) -> dict[str, object]:
        """Provenance stored on every chunk (Step 7).

        Everything a citation needs, resolvable without a join: which source,
        which document, which version, which URL, when it was fetched. The
        columns carry what gets filtered on; this carries what gets displayed.
        """
        return {
            **chunk.metadata,
            "source_id": str(document.source_id) if document.source_id else None,
            "document_id": str(document.id),
            "document_version_id": (
                str(document.source_version_id) if document.source_version_id else None
            ),
            "document_version": document.version,
            "document_title": document.title or document.original_filename,
            "original_url": extraction.metadata.get("canonical_url"),
            "content_hash": chunk.content_hash,
            "extraction_method": chunk.extraction_method,
            "crawled_at": extraction.metadata.get("crawled_at"),
            "effective_date": extraction.metadata.get("effective_date"),
            "language": chunk.language,
        }

    async def _source_url(self, document: Document) -> str | None:
        """The URL a crawled document came from, if it came from one.

        A stored HTML file carries no record of its own origin, so without this
        a re-processed page would lose its canonical URL and every chunk from it
        would become uncitable.
        """
        if document.source_id is None:
            return None
        result = await self._session.execute(
            select(Source.canonical_url).where(Source.id == document.source_id)
        )
        return result.scalar_one_or_none()

    @staticmethod
    def _bind_provenance(
        extractor: Extractor, source_url: str | None, crawled_at: str | None
    ) -> Extractor:
        """Give a crawled page back the URL it came from.

        The registry hands out one shared extractor instance per type, so a
        crawl job must not mutate it — concurrent jobs would overwrite each
        other's URL. `for_source` returns a bound copy instead.

        Only HTML needs this; a PDF carries its own metadata.
        """
        if not isinstance(extractor, HTMLDocumentExtractor) or not source_url:
            return extractor
        return extractor.for_source(source_url, crawled_at)

    def _extract(self, document: Document, *, source_url: str | None = None) -> ExtractionResult:
        """Resolve an extractor and run it, converting faults into FAILED."""
        extractor = self._registry.get(document.original_filename)
        if extractor is None:
            return ExtractionResult(
                status=ExtractionStatus.FAILED,
                source_filename=document.original_filename,
                error_message="No extractor is registered for this file type.",
            )

        if not self._storage.exists(document.storage_key):
            return ExtractionResult(
                status=ExtractionStatus.FAILED,
                source_filename=document.original_filename,
                error_message="The stored file is missing.",
            )

        extractor = self._bind_provenance(
            extractor, source_url, document.created_at.isoformat() if document.created_at else None
        )

        try:
            # A context manager because the backend may have to materialise a
            # temporary copy: the extractors stream from disk rather than hold
            # a whole PDF in memory, so they need a real file, and that file
            # must not outlive the extraction.
            with self._storage.local_path(document.storage_key) as path:
                return extractor.extract(path, original_filename=document.original_filename)
        except Exception as exc:
            # Extractors are contracted not to raise for expected conditions, so
            # reaching here is a genuine bug. Logged with a traceback, reported
            # as FAILED with a type name only — never a success-sounding message.
            logger.error(
                "extractor_crashed",
                extractor=type(extractor).__name__,
                error_type=type(exc).__name__,
                exc_info=True,
            )
            return ExtractionResult(
                status=ExtractionStatus.FAILED,
                source_filename=document.original_filename,
                error_message=f"Extraction failed unexpectedly: {type(exc).__name__}",
            )


def build_pipeline(
    session: AsyncSession, settings: Settings, *, storage: StorageBackend | None = None
) -> IngestionPipeline:
    """Construct a pipeline from settings.

    The embedding provider comes from a process-level cache, so a worker loads
    BGE-M3 once rather than once per job — the difference between a 20-second
    job and a 20-second job plus a model load.

    `storage` is injectable because a caller that has already written the blob
    must read it back from the same place. The crawler does exactly that, and
    with storage built from settings here the two silently diverged whenever
    they were not configured identically.
    """
    from app.services.embeddings.factory import get_embedding_provider
    from app.services.ingestion.registry import build_registry

    return IngestionPipeline(
        session=session,
        storage=storage or build_storage(settings),
        registry=build_registry(settings),
        embedder=get_embedding_provider(settings),
        settings=settings,
    )
