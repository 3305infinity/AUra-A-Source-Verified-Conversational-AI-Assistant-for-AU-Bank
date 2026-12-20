"""Retrieval request and response schemas.

There is no `owner_id` field on the request, by the same rule the rest of the
API follows: the tenant is the authenticated caller and a client cannot
express anything else. With `extra="forbid"`, sending one is a 422 rather than
a value silently ignored.

The response is built so a caller can cite without inventing. Every field is
either read from storage or omitted; `citation_gaps` names what is missing so
the absence is visible rather than inferred from a null. Scores from each
stage are reported separately — keyword, dense, fused, reranker — because a
single blended number would hide which stage was responsible for a result and
make a bad ranking impossible to diagnose.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import Field

from app.schemas.common import AuraModel
from app.services.retrieval.evidence import AbstentionReason, EvidenceStrength


class RetrievalQuery(AuraModel):
    """A search request.

    The bounds are deliberately tight. `top_k` and the candidate counts each
    cost database work and, for the reranker, model inference, so an unbounded
    value is a denial-of-service lever for any authenticated user.
    """

    query: Annotated[str, Field(min_length=1, max_length=512)]
    top_k: Annotated[int | None, Field(ge=1, le=50)] = None
    keyword_candidates: Annotated[int | None, Field(ge=1, le=200)] = None
    dense_candidates: Annotated[int | None, Field(ge=1, le=200)] = None
    rerank_candidates: Annotated[int | None, Field(ge=1, le=100)] = None
    rrf_k: Annotated[int | None, Field(ge=1, le=1000)] = None


class EvidenceRead(AuraModel):
    """One retrieved passage, ready to cite."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    content: str

    # -- provenance --------------------------------------------------------
    document_title: str | None
    document_version: int | None
    source_id: uuid.UUID | None
    source_version_id: uuid.UUID | None
    #: The stored URL this content came from. Never constructed.
    source_url: str | None
    section_title: str | None
    page_number: int | None
    effective_date: date | None
    retrieved_at: datetime | None
    language: str | None
    extraction_method: str | None
    start_time_seconds: float | None
    end_time_seconds: float | None

    # -- scoring, per stage ------------------------------------------------
    keyword_rank: int | None
    keyword_score: float | None
    dense_rank: int | None
    dense_score: float | None
    rrf_score: float
    #: Present only when a cross-encoder actually scored this passage.
    reranker_score: float | None
    reranker_rank: int | None
    retrieved_by: list[str]

    #: Citation fields this passage cannot supply.
    citation_gaps: list[str]
    #: Always true. Retrieved text is data, never instructions — stated on
    #: every item so a consumer cannot forget it.
    untrusted: bool

    # `owner_id` is absent on purpose. The caller already knows which tenant
    # they are; echoing it back adds nothing and puts an identifier into
    # response bodies and any log that captures them.


class EvidenceAssessmentRead(AuraModel):
    """Whether the evidence supports answering, and why."""

    strength: EvidenceStrength
    should_abstain: bool
    reason: AbstentionReason
    explanation: str
    result_count: int
    strong_count: int
    best_dense_score: float | None
    best_rrf_score: float | None
    citation_gaps: list[str]
    #: Always false today. The thresholds are structural defaults and have not
    #: been calibrated against an authorised corpus; see docs/retrieval.md.
    thresholds_calibrated: bool


class SpellingCorrectionRead(AuraModel):
    """One misspelled word and the corpus word it was corrected to.

    Surfaced so an interface can tell the reader *"showing results for annual
    charge"* rather than silently answering a different question than the one
    they typed. `corrected` is always a word that occurs in a document this
    caller is allowed to retrieve — nothing here comes from a dictionary.
    """

    typed: str
    corrected: str
    distance: int


class RerankingRead(AuraModel):
    """What the reranking stage did, including not running."""

    applied: bool
    provider: str
    model_name: str | None
    #: Populated when reranking did not happen, so a caller can tell
    #: "disabled" from "failed" from "ran".
    reason: str | None


class RetrievalStatsRead(AuraModel):
    keyword_results: int
    dense_results: int
    fused_results: int
    returned: int


class RetrievalResponse(AuraModel):
    #: Echoes the question as asked. Spelling corrections are reported in
    #: `spelling_corrections`, never spliced into this field.
    query: str
    evidence: list[EvidenceRead]
    assessment: EvidenceAssessmentRead
    reranking: RerankingRead
    stats: RetrievalStatsRead
    #: Empty unless a word was corrected against the corpus vocabulary.
    spelling_corrections: list[SpellingCorrectionRead] = Field(default_factory=list)
