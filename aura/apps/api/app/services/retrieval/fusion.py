"""Reciprocal Rank Fusion.

    RRF(d) = Σ  1 / (k + rank_i(d))
             i

summed over the retrievers that returned `d`, with `rank` 1-based.

**Why ranks and not scores.** `ts_rank_cd` returns an unbounded cover-density
number; cosine similarity returns [-1, 1]. They measure different things on
different scales, and no fixed rescaling makes them comparable — the mapping
that works for one query is wrong for the next, because `ts_rank_cd` depends
on how many query terms exist at all. RRF sidesteps this entirely by throwing
the magnitudes away and keeping only the ordering, which is the one thing both
retrievers agree on the meaning of.

**What k does.** Larger k flattens the curve, so the gap between rank 1 and
rank 2 matters less and agreement between retrievers matters more. k=60 is
the value from Cormack, Clarke and Buettcher (2009). It is a default, not a
tuned parameter: tuning it requires a labelled corpus, and no authorised one
exists here.

**A chunk found by one retriever is not penalised.** It simply sums one term
instead of two. That is the property that lets dense retrieval rescue a
cross-lingual match keyword search scored exactly 0 on, and lets keyword
search rescue an exact product code the embedding blurred.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.services.retrieval.base import Candidate, RetrievalMethod


@dataclass(frozen=True, slots=True)
class FusedCandidate:
    """One chunk after fusion, with both retrievers' views preserved.

    Nothing is discarded. The original ranks and scores travel with the result
    so a reviewer can see *why* something ranked where it did, and so the API
    can report retrieval provenance rather than an unexplained number.
    """

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    owner_id: uuid.UUID
    rrf_score: float
    keyword_rank: int | None = None
    keyword_score: float | None = None
    dense_rank: int | None = None
    dense_score: float | None = None

    @property
    def methods(self) -> tuple[RetrievalMethod, ...]:
        """Which retrievers found this chunk, in a stable order."""
        found = []
        if self.keyword_rank is not None:
            found.append(RetrievalMethod.KEYWORD)
        if self.dense_rank is not None:
            found.append(RetrievalMethod.DENSE)
        return tuple(found)

    @property
    def found_by_both(self) -> bool:
        return self.keyword_rank is not None and self.dense_rank is not None


def reciprocal_rank_fusion(
    *result_lists: list[Candidate],
    k: int = 60,
    limit: int | None = None,
) -> list[FusedCandidate]:
    """Fuse ranked candidate lists into one ranking.

    Deduplicates on `chunk_id`, which is stable across both retrievers because
    both select it from the same table.

    Ordering is fully deterministic: by fused score descending, then by
    document id and chunk id. Exact RRF ties are not an edge case — two chunks
    at ranks (1, 2) and (2, 1) across the retrievers score *identically* by
    construction — so leaving the tie to dict ordering would make the pipeline
    irreproducible for one of its most common inputs.
    """
    if k < 1:
        raise ValueError("RRF k must be at least 1")

    scores: dict[uuid.UUID, float] = {}
    keyword: dict[uuid.UUID, Candidate] = {}
    dense: dict[uuid.UUID, Candidate] = {}
    identity: dict[uuid.UUID, Candidate] = {}

    for results in result_lists:
        for candidate in results:
            if candidate.rank < 1:
                raise ValueError(
                    f"rank must be 1-based, got {candidate.rank}. A 0-based rank "
                    "would weight the top result as 1/k instead of 1/(k+1)."
                )
            scores[candidate.chunk_id] = scores.get(candidate.chunk_id, 0.0) + 1.0 / (
                k + candidate.rank
            )
            identity.setdefault(candidate.chunk_id, candidate)
            if candidate.method is RetrievalMethod.KEYWORD:
                keyword[candidate.chunk_id] = candidate
            elif candidate.method is RetrievalMethod.DENSE:
                dense[candidate.chunk_id] = candidate

    fused = [
        FusedCandidate(
            chunk_id=chunk_id,
            document_id=identity[chunk_id].document_id,
            owner_id=identity[chunk_id].owner_id,
            rrf_score=score,
            keyword_rank=keyword[chunk_id].rank if chunk_id in keyword else None,
            keyword_score=keyword[chunk_id].score if chunk_id in keyword else None,
            dense_rank=dense[chunk_id].rank if chunk_id in dense else None,
            dense_score=dense[chunk_id].score if chunk_id in dense else None,
        )
        for chunk_id, score in scores.items()
    ]

    fused.sort(key=lambda c: (-c.rrf_score, c.document_id.bytes, c.chunk_id.bytes))
    return fused[:limit] if limit is not None else fused
