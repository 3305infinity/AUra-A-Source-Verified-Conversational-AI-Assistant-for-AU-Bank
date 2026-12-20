"""The hybrid retrieval pipeline.

    query
      ├─ keyword  (PostgreSQL ts_rank_cd)  ─┐
      └─ dense    (BGE-M3 + pgvector)      ─┴─ RRF ─ rerank ─ hydrate ─ assess

Ordering is not arbitrary:

* **Embed once, then query sequentially.** The expensive part of dense
  retrieval is model inference, and that happens before either SQL query. The
  two queries that follow are cheap and indexed, and they share one
  `AsyncSession`, which is not safe for concurrent use — see `retrieve`.
* **Fusion before reranking.** The cross-encoder is the expensive stage; it
  should see a short, already-good list.
* **Reranking strictly after tenant filtering.** Every passage handed to the
  model has already passed `visible_chunk_predicate` in SQL. There is no path
  by which another tenant's text reaches a model, let alone a response.
* **Hydration after reranking.** Chunk text and provenance are fetched for
  the final shortlist only. Fetching them for all 100 fusion candidates would
  pull a great deal of text that is about to be discarded.
* **Assessment last.** Sufficiency is judged on what the caller would actually
  receive, not on the wider candidate pool.

A keyword failure and a dense failure are not symmetrical. If the embedding
provider is down, dense retrieval raises and the whole call fails rather than
quietly returning keyword-only results — a silent halving of retrieval quality
looks like a bad corpus, and would be diagnosed as one. Degraded operation
must be a decision, not an accident.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import CorpusMode, Settings
from app.core.logging import get_logger
from app.db.models import Chunk, Document, Source, SourceVersion
from app.services.embeddings.factory import get_embedding_provider
from app.services.retrieval.base import RetrievalError, RetrievalMethod
from app.services.retrieval.dense import DenseRetriever
from app.services.retrieval.evidence import (
    AbstentionReason,
    Evidence,
    EvidenceAssessment,
    EvidenceStrength,
    SufficiencyThresholds,
    assess_evidence,
)
from app.services.retrieval.filters import join_visibility, visible_chunk_predicate
from app.services.retrieval.fusion import FusedCandidate, reciprocal_rank_fusion
from app.services.retrieval.keyword import KeywordRetriever
from app.services.retrieval.rerank.base import Reranker, RerankError, RerankOutcome
from app.services.retrieval.rerank.factory import get_reranker
from app.services.retrieval.spelling import (
    CorpusVocabulary,
    SpellingCorrection,
    correct_spelling,
)

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RetrievalRequest:
    query: str
    top_k: int | None = None
    keyword_candidates: int | None = None
    dense_candidates: int | None = None
    rerank_candidates: int | None = None
    rrf_k: int | None = None


@dataclass(frozen=True, slots=True)
class RetrievalResponse:
    query: str
    evidence: tuple[Evidence, ...]
    assessment: EvidenceAssessment
    reranking: RerankOutcome
    keyword_count: int
    dense_count: int
    fused_count: int
    #: Misspelled words that were corrected against the corpus vocabulary
    #: before searching. Empty on the overwhelming majority of questions.
    #: Reported rather than applied silently: a reader who gets results for
    #: "annual charge" after typing "anual chrge" is owed the reason, and an
    #: operator debugging an odd result set needs to see that the query the
    #: index saw was not the query that was typed.
    spelling_corrections: tuple[SpellingCorrection, ...] = ()


class RetrievalService:
    """Runs the full pipeline for one tenant."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        reranker: Reranker | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        # Read once, here, so both retrievers and the hydration query cannot
        # disagree about which corpus this request is allowed to see.
        self._corpus_mode = settings.effective_corpus_mode
        self._keyword = KeywordRetriever(
            session,
            fts_config=settings.retrieval_fts_config,
            corpus_mode=self._corpus_mode,
        )
        self._dense = DenseRetriever(
            session,
            get_embedding_provider(settings),
            corpus_mode=self._corpus_mode,
        )
        self._reranker = reranker if reranker is not None else get_reranker(settings)
        self._vocabulary = (
            CorpusVocabulary(session, self._corpus_mode)
            if settings.retrieval_spelling_correction
            else None
        )

    @property
    def thresholds(self) -> SufficiencyThresholds:
        return SufficiencyThresholds(
            min_results=self._settings.evidence_min_results,
            min_rrf_score=self._settings.evidence_min_rrf_score,
            min_dense_similarity=self._settings.evidence_min_dense_similarity,
            weak_dense_similarity=self._settings.evidence_weak_dense_similarity,
        )

    @property
    def corpus_mode(self) -> CorpusMode:
        return self._corpus_mode

    async def authorised_corpus_is_empty(self, owner_id: uuid.UUID) -> bool:
        """Whether this tenant has anything retrievable at all, right now.

        Asked only when a question has already failed to retrieve anything,
        so it never runs on the answering path. The distinction it draws
        matters to the person who asked: "we have no authorised documents
        indexed" and "we have documents and none of them cover this" are
        different facts, and only one of them is worth rephrasing a question
        over. Before this, both produced the same sentence.

        `EXISTS` rather than `COUNT`: the answer is a yes/no, and on a corpus
        of any size counting every visible row to learn whether there is one
        is work nobody asked for.
        """
        statement = join_visibility(select(Chunk.id)).where(
            visible_chunk_predicate(owner_id, self._corpus_mode)
        )
        found = await self._session.scalar(select(statement.exists()))
        return not bool(found)

    async def retrieve(self, request: RetrievalRequest, owner_id: uuid.UUID) -> RetrievalResponse:
        settings = self._settings
        query = request.query.strip()[: settings.retrieval_max_query_chars]

        top_k = request.top_k or settings.retrieval_top_k
        keyword_limit = request.keyword_candidates or settings.retrieval_keyword_candidates
        dense_limit = request.dense_candidates or settings.retrieval_dense_candidates
        rerank_limit = request.rerank_candidates or settings.retrieval_rerank_candidates
        rrf_k = request.rrf_k or settings.retrieval_rrf_k

        if not query:
            return RetrievalResponse(
                query=request.query,
                evidence=(),
                assessment=assess_evidence([], self.thresholds, query_was_empty=True),
                reranking=RerankOutcome(
                    items=(),
                    applied=False,
                    provider=self._reranker.name,
                    reason="No query to rerank.",
                ),
                keyword_count=0,
                dense_count=0,
                fused_count=0,
            )

        # Rescue a misspelled question before either retriever sees it. This
        # sits here, above both, because a typo defeats keyword and dense
        # search alike and the correction has to reach the embedding too — a
        # fix applied only to the tsquery would leave half the hybrid broken.
        #
        # `search_query` is a second variable rather than a reassignment of
        # `query` on purpose. `RetrievalResponse.query` is part of the API
        # contract and has always echoed back what the caller asked; a reader
        # comparing their question to the response must not find words they
        # never typed spliced into it. Only `search_query` is widened, exactly
        # as the multilingual augmentation is one layer up.
        corrections: tuple[SpellingCorrection, ...] = ()
        search_query = query
        if self._vocabulary is not None:
            correction = correct_spelling(query, await self._vocabulary.words(owner_id))
            if correction.was_corrected:
                search_query = correction.corrected[: settings.retrieval_max_query_chars]
                corrections = correction.corrections
                logger.info(
                    "retrieval_spelling_corrected",
                    # Corpus vocabulary and the token it replaced — banking
                    # words, not personal data. Logged because a correction
                    # changes which documents can be found, and a retrieval
                    # decision nobody can reconstruct is not auditable.
                    corrected=[f"{c.typed}->{c.corrected}" for c in corrections],
                )

        # Embed first, then query. The two searches are NOT run concurrently:
        # they share one `AsyncSession`, and a session is not safe for
        # concurrent use — `asyncio.gather` over both raises "this session is
        # provisioning a new connection". Running them in parallel would need
        # a second session and therefore a second connection per request,
        # which is a real cost for a small gain, because the expensive step is
        # model inference and that is already done by this point. The two SQL
        # round-trips that remain are cheap and indexed.
        query_embedding = await self._dense.embed(search_query)
        keyword_results = await self._keyword.search(search_query, owner_id, limit=keyword_limit)
        dense_results = await self._dense.search_with_embedding(
            query_embedding, owner_id, limit=dense_limit
        )

        fused = reciprocal_rank_fusion(keyword_results, dense_results, k=rrf_k)
        shortlist = fused[: max(rerank_limit, top_k)]

        if not shortlist:
            return RetrievalResponse(
                query=query,
                evidence=(),
                assessment=assess_evidence([], self.thresholds),
                reranking=RerankOutcome(
                    items=(),
                    applied=False,
                    provider=self._reranker.name,
                    reason="Nothing was retrieved to rerank.",
                ),
                keyword_count=len(keyword_results),
                dense_count=len(dense_results),
                fused_count=0,
                spelling_corrections=corrections,
            )

        # Hydrate before reranking: the model needs the passage text. Only the
        # shortlist is fetched, never the full candidate pool.
        rows = await self._hydrate(shortlist, owner_id)

        # The corrected form, not the typed one: the cross-encoder scores
        # (query, passage) pairs, and scoring a misspelled query against the
        # passages a corrected query found would undo the correction at the
        # last stage.
        reranking = await self._maybe_rerank(search_query, shortlist, rows, limit=top_k)

        ordered = self._final_order(shortlist, reranking, top_k)
        evidence = tuple(
            self._to_evidence(candidate, rows[candidate.chunk_id], reranking)
            for candidate in ordered
            if candidate.chunk_id in rows
        )

        assessment = assess_evidence(list(evidence), self.thresholds)

        logger.info(
            "retrieval_completed",
            keyword=len(keyword_results),
            dense=len(dense_results),
            fused=len(fused),
            returned=len(evidence),
            reranked=reranking.applied,
            strength=assessment.strength.value,
            abstain=assessment.should_abstain,
        )
        return RetrievalResponse(
            query=query,
            evidence=evidence,
            assessment=assessment,
            reranking=reranking,
            keyword_count=len(keyword_results),
            dense_count=len(dense_results),
            fused_count=len(fused),
            spelling_corrections=corrections,
        )

    # ------------------------------------------------------------------ #
    # Stages
    # ------------------------------------------------------------------ #

    async def _hydrate(
        self, candidates: list[FusedCandidate], owner_id: uuid.UUID
    ) -> dict[uuid.UUID, Any]:
        """Fetch chunk text and provenance for a shortlist.

        The visibility rules are repeated here even though every id came from
        a query that already applied them. It costs nothing and means this
        method is safe in isolation: a future caller that passes ids from
        somewhere less careful still cannot read across tenants, and cannot
        pull an unapproved document's text back in after the corpus filter
        excluded it from both retrievers.
        """
        chunk_ids = [c.chunk_id for c in candidates]
        statement = (
            select(
                Chunk.id,
                Chunk.content,
                Chunk.section_title,
                Chunk.page_number,
                Chunk.language,
                Chunk.extraction_method,
                Chunk.start_time_seconds,
                Chunk.end_time_seconds,
                Chunk.owner_id,
                Document.id.label("document_id"),
                Document.title.label("document_title"),
                Document.original_filename.label("document_filename"),
                Document.updated_at.label("indexed_at"),
                Document.version.label("document_version"),
                Document.source_id,
                Document.source_version_id,
                SourceVersion.effective_date,
                SourceVersion.fetched_at,
                SourceVersion.fetched_url,
                SourceVersion.title.label("version_title"),
                Source.canonical_url,
            )
            .join(
                Document,
                and_(Chunk.document_id == Document.id, Chunk.owner_id == Document.owner_id),
            )
            .outerjoin(
                SourceVersion,
                and_(
                    Document.source_version_id == SourceVersion.id,
                    Document.owner_id == SourceVersion.owner_id,
                ),
            )
            .outerjoin(
                Source,
                and_(Document.source_id == Source.id, Document.owner_id == Source.owner_id),
            )
            .where(
                Chunk.id.in_(chunk_ids),
                visible_chunk_predicate(owner_id, self._corpus_mode),
            )
        )
        rows = (await self._session.execute(statement)).all()
        return {row.id: row for row in rows}

    async def _maybe_rerank(
        self,
        query: str,
        shortlist: list[FusedCandidate],
        rows: dict[uuid.UUID, Any],
        *,
        limit: int,
    ) -> RerankOutcome:
        """Rerank, or report honestly why it did not happen.

        A reranker failure does not fail the request. Retrieval already
        produced a usable fused ranking, and losing the whole answer because
        an optional refinement was unavailable would be a worse outcome than
        returning the fused order and saying so.
        """
        passages = [(c.chunk_id, rows[c.chunk_id].content) for c in shortlist if c.chunk_id in rows]
        try:
            return await self._reranker.rerank(query, passages, limit=limit)
        except RerankError as exc:
            logger.warning("rerank_unavailable", error_type=type(exc).__name__)
            return RerankOutcome(
                items=(),
                applied=False,
                provider=self._reranker.name,
                reason=f"Reranking was unavailable: {exc}",
            )

    @staticmethod
    def _final_order(
        shortlist: list[FusedCandidate], reranking: RerankOutcome, top_k: int
    ) -> list[FusedCandidate]:
        """Reranked order when reranking ran, fused order otherwise."""
        if not reranking.applied:
            return shortlist[:top_k]

        by_id = {c.chunk_id: c for c in shortlist}
        ordered = [by_id[item.chunk_id] for item in reranking.items if item.chunk_id in by_id]
        # Anything the reranker did not return keeps its fused position behind
        # what it did, so a truncating reranker cannot drop results silently.
        seen = {item.chunk_id for item in reranking.items}
        ordered.extend(c for c in shortlist if c.chunk_id not in seen)
        return ordered[:top_k]

    def _to_evidence(
        self, candidate: FusedCandidate, row: Any, reranking: RerankOutcome
    ) -> Evidence:
        rerank_by_id = {item.chunk_id: item for item in reranking.items}
        scored = rerank_by_id.get(candidate.chunk_id)

        # Prefer the version's fetched URL — it records where this exact
        # version actually came from — and fall back to the source's canonical
        # URL. Never construct one.
        source_url = getattr(row, "fetched_url", None) or getattr(row, "canonical_url", None)
        title = getattr(row, "document_title", None) or getattr(row, "version_title", None)

        return Evidence(
            chunk_id=candidate.chunk_id,
            document_id=row.document_id,
            owner_id=row.owner_id,
            content=row.content,
            document_version=getattr(row, "document_version", None),
            source_id=getattr(row, "source_id", None),
            source_version_id=getattr(row, "source_version_id", None),
            source_url=source_url,
            document_title=title,
            document_filename=getattr(row, "document_filename", None),
            indexed_at=getattr(row, "indexed_at", None),
            section_title=getattr(row, "section_title", None),
            page_number=getattr(row, "page_number", None),
            effective_date=getattr(row, "effective_date", None),
            retrieved_at=getattr(row, "fetched_at", None),
            language=getattr(row, "language", None),
            extraction_method=getattr(row, "extraction_method", None),
            start_time_seconds=getattr(row, "start_time_seconds", None),
            end_time_seconds=getattr(row, "end_time_seconds", None),
            keyword_rank=candidate.keyword_rank,
            keyword_score=candidate.keyword_score,
            dense_rank=candidate.dense_rank,
            dense_score=candidate.dense_score,
            rrf_score=candidate.rrf_score,
            reranker_score=scored.score if scored else None,
            reranker_rank=scored.rank if scored else None,
            retrieved_by=candidate.methods,
            untrusted=True,
        )


__all__ = [
    "AbstentionReason",
    "EvidenceStrength",
    "RetrievalError",
    "RetrievalMethod",
    "RetrievalRequest",
    "RetrievalResponse",
    "RetrievalService",
]
