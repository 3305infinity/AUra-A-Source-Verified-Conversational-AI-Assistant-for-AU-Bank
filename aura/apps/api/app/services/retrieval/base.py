"""Shared retrieval types.

`Candidate` is what a retriever returns and what fusion consumes. It carries
provenance from the moment a row leaves the database, so that by the time a
result reaches a caller there is never a question of which retriever found it
or what it scored — the alternative is reconstructing that afterwards from
score shapes, which is guesswork.

Scores are deliberately *not* normalised into a common range here. A
`ts_rank_cd` value and a cosine similarity measure different things on
different scales, and rescaling them to look comparable would invent a
comparability that does not exist. Reciprocal Rank Fusion consumes ranks
precisely so that it never has to.
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass


class RetrievalMethod(str, enum.Enum):
    KEYWORD = "keyword"
    DENSE = "dense"


class RetrievalError(RuntimeError):
    """Retrieval could not be carried out.

    Distinct from "no results": an empty result set is an answer, a failure is
    not, and collapsing the two would let a broken embedding provider look
    like a question nobody has documentation for.
    """


@dataclass(frozen=True, slots=True)
class Candidate:
    """One chunk found by one retriever.

    `rank` is 1-based and dense within a single retriever's output, because
    that is what RRF's `1 / (k + rank)` expects. A gap in the ranks would
    silently change the fused weighting.
    """

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    owner_id: uuid.UUID
    method: RetrievalMethod
    rank: int
    score: float
