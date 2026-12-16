"""Document, chunk and embedding repositories.

Deletion is the sharpest contrast with Cook_GPT. Phase 0 SEC-14 found deletion
implemented as a similarity query capped at 1 000 results, with any shortfall
reported to the user as success. Here deletion is a single `DELETE ... WHERE
id = :id AND owner_id = :owner`, and `DeletionResult` reports the exact counts
the database returned. There is no best-effort path and nothing to report
optimistically.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models import Chunk, Document, Embedding, ProcessingStatus

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class DeletionResult:
    """Exact outcome of a delete. Counts come from the database, not an estimate."""

    document_deleted: bool
    chunks_deleted: int
    embeddings_deleted: int
    storage_key: str | None = None


class DocumentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_for_owner(self, document_id: uuid.UUID, owner_id: uuid.UUID) -> Document | None:
        stmt = select(Document).where(Document.id == document_id, Document.owner_id == owner_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        status: ProcessingStatus | None = None,
        source_id: uuid.UUID | None = None,
    ) -> Sequence[Document]:
        stmt = select(Document).where(Document.owner_id == owner_id)
        if status is not None:
            stmt = stmt.where(Document.processing_status == status)
        if source_id is not None:
            stmt = stmt.where(Document.source_id == source_id)
        stmt = stmt.order_by(Document.created_at.desc()).limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def count_for_owner(
        self, owner_id: uuid.UUID, *, status: ProcessingStatus | None = None
    ) -> int:
        stmt = select(func.count(Document.id)).where(Document.owner_id == owner_id)
        if status is not None:
            stmt = stmt.where(Document.processing_status == status)
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def find_duplicate(
        self, owner_id: uuid.UUID, content_hash: str, version: int = 1
    ) -> Document | None:
        """Find an identical prior upload by this owner (same bytes, same version)."""
        stmt = select(Document).where(
            Document.owner_id == owner_id,
            Document.content_hash == content_hash,
            Document.version == version,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def next_version(self, owner_id: uuid.UUID, content_hash: str) -> int:
        """Next version number for re-uploaded identical content."""
        stmt = select(func.max(Document.version)).where(
            Document.owner_id == owner_id, Document.content_hash == content_hash
        )
        result = await self._session.execute(stmt)
        current = result.scalar_one_or_none()
        return int(current) + 1 if current else 1

    async def create(
        self,
        *,
        owner_id: uuid.UUID,
        original_filename: str,
        storage_key: str,
        mime_type: str,
        file_size: int,
        content_hash: str,
        version: int = 1,
        source_id: uuid.UUID | None = None,
        source_version_id: uuid.UUID | None = None,
        title: str | None = None,
        processing_status: ProcessingStatus = ProcessingStatus.PENDING,
    ) -> Document:
        document = Document(
            owner_id=owner_id,
            original_filename=original_filename,
            storage_key=storage_key,
            mime_type=mime_type,
            file_size=file_size,
            content_hash=content_hash,
            version=version,
            source_id=source_id,
            # Set by the crawler so a document knows which version it carries.
            # An uploaded document has neither and stays NULL.
            source_version_id=source_version_id,
            title=title,
            processing_status=processing_status,
        )
        self._session.add(document)
        await self._session.flush()
        return document

    async def set_status(
        self,
        document: Document,
        status: ProcessingStatus,
        *,
        error: str | None = None,
    ) -> None:
        document.processing_status = status
        # Truncated: this is operator-facing detail, not a place for payload text.
        document.processing_error = error[:2000] if error else None
        await self._session.flush()

    async def delete_for_owner(self, document_id: uuid.UUID, owner_id: uuid.UUID) -> DeletionResult:
        """Delete a document and its dependents, reporting exact counts.

        Cascades would delete the children for us, but we count and delete them
        explicitly so the response can state precisely what was removed. Phase 0
        SEC-14's failure mode was reporting a deletion that had not fully
        happened; an accurate count is the fix.

        The caller owns the transaction boundary and is responsible for removing
        the stored blob only after the commit succeeds.
        """
        document = await self.get_for_owner(document_id, owner_id)
        if document is None:
            return DeletionResult(document_deleted=False, chunks_deleted=0, embeddings_deleted=0)

        storage_key = document.storage_key

        embeddings_deleted = (
            await self._session.execute(
                delete(Embedding).where(
                    Embedding.owner_id == owner_id,
                    Embedding.chunk_id.in_(
                        select(Chunk.id).where(Chunk.document_id == document_id)
                    ),
                )
            )
        ).rowcount or 0

        chunks_deleted = (
            await self._session.execute(
                delete(Chunk).where(Chunk.document_id == document_id, Chunk.owner_id == owner_id)
            )
        ).rowcount or 0

        document_rows = (
            await self._session.execute(
                delete(Document).where(Document.id == document_id, Document.owner_id == owner_id)
            )
        ).rowcount or 0

        logger.info(
            "document_deleted",
            document_id=str(document_id),
            chunks_deleted=chunks_deleted,
            embeddings_deleted=embeddings_deleted,
        )
        return DeletionResult(
            document_deleted=document_rows > 0,
            chunks_deleted=int(chunks_deleted),
            embeddings_deleted=int(embeddings_deleted),
            storage_key=storage_key,
        )


class ChunkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def bulk_create(self, chunks: list[Chunk]) -> list[Chunk]:
        self._session.add_all(chunks)
        await self._session.flush()
        return chunks

    async def delete_for_document(
        self, document_id: uuid.UUID, owner_id: uuid.UUID
    ) -> tuple[int, int]:
        """Remove a document's chunks and embeddings. Returns (embeddings, chunks).

        This is what makes re-processing idempotent: a retry after a partial
        failure replaces the previous output instead of appending a second set
        of chunks with duplicate indices.
        """
        embeddings_deleted = (
            await self._session.execute(
                delete(Embedding).where(
                    Embedding.owner_id == owner_id,
                    Embedding.chunk_id.in_(
                        select(Chunk.id).where(
                            Chunk.document_id == document_id, Chunk.owner_id == owner_id
                        )
                    ),
                )
            )
        ).rowcount or 0

        chunks_deleted = (
            await self._session.execute(
                delete(Chunk).where(Chunk.document_id == document_id, Chunk.owner_id == owner_id)
            )
        ).rowcount or 0

        await self._session.flush()
        return int(embeddings_deleted), int(chunks_deleted)

    async def list_for_document(
        self, document_id: uuid.UUID, owner_id: uuid.UUID
    ) -> Sequence[Chunk]:
        stmt = (
            select(Chunk)
            .where(Chunk.document_id == document_id, Chunk.owner_id == owner_id)
            .order_by(Chunk.chunk_index)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def count_for_document(self, document_id: uuid.UUID, owner_id: uuid.UUID) -> int:
        stmt = select(func.count(Chunk.id)).where(
            Chunk.document_id == document_id, Chunk.owner_id == owner_id
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())


class EmbeddingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def bulk_create(self, embeddings: list[Embedding]) -> list[Embedding]:
        self._session.add_all(embeddings)
        await self._session.flush()
        return embeddings

    async def get_for_chunk(
        self, chunk_id: uuid.UUID, owner_id: uuid.UUID, model_name: str
    ) -> Embedding | None:
        stmt = select(Embedding).where(
            Embedding.chunk_id == chunk_id,
            Embedding.owner_id == owner_id,
            Embedding.model_name == model_name,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def count_for_owner(self, owner_id: uuid.UUID) -> int:
        stmt = select(func.count(Embedding.id)).where(Embedding.owner_id == owner_id)
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def count_for_document(self, document_id: uuid.UUID, owner_id: uuid.UUID) -> int:
        """How many vectors actually exist for a document.

        Embeddings hang off chunks, not documents, so this joins rather than
        filtering on a `document_id` column — there isn't one. The owner
        predicate is applied to the embedding rows as well as the chunks, so a
        mismatched pair cannot be counted into another tenant's total.

        This is what lets the status endpoint distinguish "chunked" from
        "indexed". Chunks without vectors are not retrievable, and reporting
        that state as success is the specific thing Task 3 forbids.
        """
        stmt = (
            select(func.count(Embedding.id))
            .join(Chunk, Chunk.id == Embedding.chunk_id)
            .where(
                Chunk.document_id == document_id,
                Chunk.owner_id == owner_id,
                Embedding.owner_id == owner_id,
            )
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def find_reusable_vectors(
        self,
        *,
        owner_id: uuid.UUID,
        content_hashes: Sequence[str],
        model_name: str,
        model_revision: str | None,
        exclude_document_id: uuid.UUID | None = None,
    ) -> dict[str, list[float]]:
        """Existing vectors for identical chunk text, keyed by content hash.

        This is the mechanism behind section-level incremental reprocessing: a
        re-crawled page whose fee table changed re-embeds the fee table, not the
        twelve unchanged sections around it.

        Three filters are load-bearing, not optimisations:

        * `owner_id` — a vector must never cross a tenant boundary, even though
          identical public text could legitimately exist in two tenants.
        * `model_name` and `model_revision` — vectors from different weights are
          not comparable, so reuse across revisions would silently corrupt the
          vector space. A NULL revision only matches a NULL revision.
        * `exclude_document_id` — skip the document being reprocessed, whose
          own rows are about to be deleted.
        """
        if not content_hashes:
            return {}

        stmt = (
            select(Chunk.content_hash, Embedding.vector)
            .join(Embedding, Embedding.chunk_id == Chunk.id)
            .where(
                Chunk.owner_id == owner_id,
                Embedding.owner_id == owner_id,
                Chunk.content_hash.in_(list(set(content_hashes))),
                Embedding.model_name == model_name,
                Embedding.model_revision.is_(None)
                if model_revision is None
                else Embedding.model_revision == model_revision,
            )
        )
        if exclude_document_id is not None:
            stmt = stmt.where(Chunk.document_id != exclude_document_id)

        rows = (await self._session.execute(stmt)).all()
        # First match per hash wins; identical text yields identical vectors
        # under a fixed model, so any match is as good as another.
        found: dict[str, list[float]] = {}
        for content_hash, vector in rows:
            if content_hash not in found and vector is not None:
                found[content_hash] = [float(value) for value in vector]
        return found
