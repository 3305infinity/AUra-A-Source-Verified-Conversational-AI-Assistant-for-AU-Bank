"""Dense vector retrieval over chunk embeddings.

Reuses the embedding provider ingestion already uses — the same cached
instance, the same pinned revision, via `embed_query` rather than
`embed_documents`. That separation exists because an asymmetric model needs a
different instruction prefix for queries; BGE-M3 is symmetric and needs none,
but calling the right method means swapping in an asymmetric model later does
not silently degrade retrieval.

**Everything happens in the database.** The ordering, the distance computation
and the limit are all SQL. Loading vectors into Python to sort them would mean
transferring 4 KB per row for every candidate chunk in the tenant — at 200 000
chunks that is 800 MB per query — and would also bypass the HNSW index
entirely. The only vector that crosses the boundary is the query's own.

**Model identity is part of the filter.** Vectors produced by different models,
or different revisions of one model, are not comparable: cosine distance
between them is a number with no meaning. The query therefore restricts to
embeddings whose `model_name` matches the provider now in use. Without this, a
re-embedding that is half-finished would return a mix of old and new vectors
ranked against each other, and the symptom would be inexplicably poor results
rather than an error.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass

from sqlalchemy import Float, and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import CorpusMode
from app.core.logging import get_logger
from app.db.models import Chunk, Embedding
from app.services.embeddings.base import EmbeddingError, EmbeddingProvider
from app.services.retrieval.base import Candidate, RetrievalError, RetrievalMethod
from app.services.retrieval.filters import join_visibility, visible_chunk_predicate

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class QueryEmbedding:
    """A query vector plus the model that produced it.

    The model name travels with the vector because it is part of the query:
    vectors from different models are not comparable, so the search must
    restrict to embeddings written by this same model.
    """

    vector: list[float]
    model_name: str


class DenseRetriever:
    """Cosine-similarity search within one tenant."""

    def __init__(
        self,
        session: AsyncSession,
        provider: EmbeddingProvider,
        *,
        corpus_mode: CorpusMode = CorpusMode.development,
    ) -> None:
        self._session = session
        self._provider = provider
        self._corpus_mode = corpus_mode

    @property
    def model_name(self) -> str:
        return self._provider.model_name

    async def embed(self, query: str) -> QueryEmbedding:
        """Embed the query. Separated from `search` on purpose.

        This is the one slow step in the whole pipeline — model inference —
        and it touches no database. Keeping it separate lets the orchestrator
        pay for it once, before any SQL, rather than holding a session open
        across it.

        Raises `RetrievalError` if the provider fails. That is deliberately
        not an empty result: "the model would not load" and "no document
        covers this" demand opposite responses from a caller, and returning
        nothing for both would let an outage read as an honest I-don't-know.
        """
        try:
            # Synchronous and CPU-bound; a thread keeps it off the event loop
            # so one query cannot stall the whole worker.
            result = await asyncio.to_thread(self._provider.embed_query, query)
        except EmbeddingError as exc:
            logger.error(
                "dense_query_embedding_failed",
                error_type=type(exc).__name__,
                error=str(exc),
                cause_type=type(exc.__cause__).__name__ if exc.__cause__ else None,
                cause=str(exc.__cause__) if exc.__cause__ else None,
            )
            raise RetrievalError(
                f"The embedding provider could not embed the query: {exc}"
            ) from exc

        return QueryEmbedding(vector=list(result.vectors[0]), model_name=result.model_name)

    async def search(self, query: str, owner_id: uuid.UUID, *, limit: int) -> list[Candidate]:
        """Embed the query and search. Convenience for standalone use."""
        text = query.strip()
        if not text:
            return []
        return await self.search_with_embedding(await self.embed(text), owner_id, limit=limit)

    async def search_with_embedding(
        self, embedding: QueryEmbedding, owner_id: uuid.UUID, *, limit: int
    ) -> list[Candidate]:
        """Search using an already-computed query vector."""
        vector = embedding.vector

        # pgvector's `<=>` is cosine *distance* in [0, 2]. Similarity is
        # 1 - distance, computed in SQL so the ordering and the reported score
        # cannot disagree.
        distance = Embedding.vector.cosine_distance(vector)
        similarity = (1 - distance).cast(Float)

        statement = (
            select(
                Chunk.id,
                Chunk.document_id,
                Chunk.owner_id,
                similarity.label("score"),
            )
            .join(
                Embedding,
                and_(
                    Embedding.chunk_id == Chunk.id,
                    Embedding.owner_id == Chunk.owner_id,
                ),
            )
            .where(Embedding.model_name == embedding.model_name)
            .order_by(
                distance.asc(),
                # Deterministic ties. Exactly equal distances are common with
                # duplicated boilerplate, and fusion downstream reads rank
                # position, so an arbitrary order would make results
                # irreproducible.
                Chunk.document_id.asc(),
                Chunk.chunk_index.asc(),
                Chunk.id.asc(),
            )
            .limit(limit)
        )
        statement = join_visibility(statement).where(
            visible_chunk_predicate(owner_id, self._corpus_mode)
        )

        rows = (await self._session.execute(statement)).all()

        logger.info(
            "dense_search_completed",
            results=len(rows),
            limit=limit,
            model=embedding.model_name,
        )
        return [
            Candidate(
                chunk_id=row.id,
                document_id=row.document_id,
                owner_id=row.owner_id,
                method=RetrievalMethod.DENSE,
                rank=position,
                score=float(row.score),
            )
            for position, row in enumerate(rows, start=1)
        ]
