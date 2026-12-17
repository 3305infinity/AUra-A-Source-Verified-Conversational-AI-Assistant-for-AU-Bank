"""Reranker interface.

A reranker re-scores (query, passage) pairs with a cross-encoder, which reads
both texts together rather than comparing two independently computed vectors.
That is why it is more accurate than retrieval and also why it is too slow to
run over a whole corpus: it only ever sees the shortlist fusion produced.

The interface exists mainly to make **absence** representable. The weights are
a separate multi-gigabyte download, so "no reranker" is the normal state on a
fresh machine, not an error. What must never happen is the tempting shortcut
of leaving results in fusion order and labelling the RRF score as a reranker
score — that reports a model's judgement where none was made. `RerankOutcome`
therefore carries `applied`, and a disabled or failed reranker returns results
with `score=None`, never a stand-in number.
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass


class RerankError(RuntimeError):
    """Reranking could not be carried out."""


class RerankerUnavailableError(RerankError):
    """The model is not present or could not be loaded. Message names the remedy."""


@dataclass(frozen=True, slots=True)
class RerankedItem:
    chunk_id: uuid.UUID
    #: The cross-encoder's relevance score. `None` only when no reranking
    #: happened, which `RerankOutcome.applied` also reports.
    score: float | None
    #: 1-based position after reranking, or None when reranking did not run.
    rank: int | None


@dataclass(frozen=True, slots=True)
class RerankOutcome:
    """The result of asking for reranking, including "it did not happen".

    `applied=False` with a populated `reason` is a first-class answer. A
    caller rendering citations uses it to omit a reranker score entirely
    rather than show a misleading one.
    """

    items: tuple[RerankedItem, ...]
    applied: bool
    provider: str
    model_name: str | None = None
    reason: str | None = None


class Reranker(ABC):
    """Re-scores a shortlist against the query."""

    name: str = "base"

    @abstractmethod
    async def rerank(
        self, query: str, passages: list[tuple[uuid.UUID, str]], *, limit: int | None = None
    ) -> RerankOutcome:
        """Score each passage against the query, best first.

        `passages` is already tenant-filtered — reranking happens strictly
        after retrieval, so no passage reaches a model unless the caller was
        entitled to see it.
        """

    @abstractmethod
    def is_ready(self) -> bool:
        """Whether scoring would work right now without further setup."""
