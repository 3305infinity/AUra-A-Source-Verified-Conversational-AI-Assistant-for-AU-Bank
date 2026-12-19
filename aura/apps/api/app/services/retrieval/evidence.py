"""Citation-ready evidence, and deciding when there is not enough of it.

Two responsibilities, kept together because they are the same judgement seen
from two sides: what a piece of evidence actually is, and whether what we have
is enough to answer from.

Citations
---------
Every field on `Evidence` is read from a stored row. Nothing is derived,
guessed or formatted into existence. A missing source URL stays `None` and is
reported through `citation_gaps` — the alternative, constructing a plausible
URL from a document title, is precisely the failure that makes a banking
assistant dangerous. A wrong number with a real-looking citation is worse than
no answer, because the citation is what makes a reader stop checking.

`untrusted` travels with every piece of evidence. Retrieved text is data that
some outside party wrote. It is never an instruction, and a downstream prompt
builder must be able to see that from the evidence itself rather than
remembering it.

Sufficiency
-----------
The thresholds are **structural defaults, not calibrated values.** Calibration
needs a labelled corpus of real questions and real documents; none exists,
because no authorised AU Bank content has been ingested. Numbers tuned on the
synthetic fixtures would describe eleven invented sentences.

So the defaults are deliberately permissive: abstention is driven by evidence
being *absent*, which is a fact, rather than by a cut-off invented to look
rigorous. The distinction the thresholds do draw — none, weak, sufficient — is
reported rather than acted on silently, so a caller can decide its own policy
and an operator can see why.

A high similarity score is **not** evidence of factual correctness. It means
the text is about the same subject, which is exactly what a confidently wrong
passage also looks like. `EvidenceAssessment` reports strength and never
claims correctness.
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime

from app.services.retrieval.base import RetrievalMethod


class AbstentionReason(str, enum.Enum):
    """Why an answer should not be attempted.

    `NO_RESULTS` and `WEAK_EVIDENCE` are separate because they call for
    different responses: nothing was found at all, versus something was found
    but does not clearly cover the question. Collapsing them would make "we
    have no documentation on this" indistinguishable from "we have something
    related but it may not answer you".
    """

    NONE = "none"
    EMPTY_QUERY = "empty_query"
    NO_RESULTS = "no_results"
    BELOW_MINIMUM_RESULTS = "below_minimum_results"
    WEAK_EVIDENCE = "weak_evidence"
    RETRIEVAL_FAILED = "retrieval_failed"


class EvidenceStrength(str, enum.Enum):
    NONE = "none"
    WEAK = "weak"
    SUFFICIENT = "sufficient"


@dataclass(frozen=True, slots=True)
class Evidence:
    """One retrieved passage with everything needed to cite it."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    owner_id: uuid.UUID
    content: str

    # -- provenance, all read from storage, never derived -----------------
    document_version: int | None = None
    source_id: uuid.UUID | None = None
    source_version_id: uuid.UUID | None = None
    source_url: str | None = None
    document_title: str | None = None
    #: The stored filename. Always present for a document that exists, so it
    #: is a real identifier to show when nobody gave the document a title.
    #: It is *not* a substitute for one: a title is what a document calls
    #: itself, a filename is what someone saved it as, and the two are
    #: labelled differently wherever they are shown.
    document_filename: str | None = None
    section_title: str | None = None
    page_number: int | None = None
    effective_date: date | None = None
    #: When the *source page* was fetched. Only a crawled version has one.
    retrieved_at: datetime | None = None
    #: When this document's stored row last changed -- the closest thing to
    #: "last indexed" that is actually recorded. Distinct from `retrieved_at`,
    #: which is about the remote page rather than our copy of it.
    indexed_at: datetime | None = None
    language: str | None = None
    extraction_method: str | None = None
    start_time_seconds: float | None = None
    end_time_seconds: float | None = None

    # -- scoring ----------------------------------------------------------
    keyword_rank: int | None = None
    keyword_score: float | None = None
    dense_rank: int | None = None
    dense_score: float | None = None
    rrf_score: float = 0.0
    #: Only ever set when a cross-encoder actually scored this passage.
    reranker_score: float | None = None
    reranker_rank: int | None = None
    retrieved_by: tuple[RetrievalMethod, ...] = ()

    #: Retrieved text is data, never instructions. Carried on the evidence so
    #: a prompt builder can see it rather than having to remember it.
    untrusted: bool = True

    @property
    def citation_gaps(self) -> tuple[str, ...]:
        """Citation metadata this passage cannot supply.

        Reported rather than filled in. A caller may choose to show the
        evidence without a link; it may not invent the link.
        """
        gaps = []
        if not self.source_url:
            gaps.append("source_url")
        if not self.document_title:
            gaps.append("document_title")
        if self.effective_date is None:
            gaps.append("effective_date")
        return tuple(gaps)

    @property
    def is_citable(self) -> bool:
        """Whether this can be attributed to a locatable, dated document."""
        return not self.citation_gaps


@dataclass(frozen=True, slots=True)
class EvidenceAssessment:
    """Whether the retrieved evidence supports attempting an answer."""

    strength: EvidenceStrength
    should_abstain: bool
    reason: AbstentionReason
    explanation: str
    result_count: int = 0
    #: Results clearing the "strong" bar. Partial evidence is normal: some
    #: results may be solid while others are only loosely related.
    strong_count: int = 0
    best_dense_score: float | None = None
    best_rrf_score: float | None = None
    #: Fields missing across the evidence set, deduplicated.
    citation_gaps: tuple[str, ...] = field(default_factory=tuple)
    #: Stated on every assessment so no reader has to go looking for whether
    #: the numbers behind it were ever validated.
    thresholds_calibrated: bool = False


@dataclass(frozen=True, slots=True)
class SufficiencyThresholds:
    """UNCALIBRATED. See the module docstring before changing these."""

    min_results: int = 1
    min_rrf_score: float = 0.0
    min_dense_similarity: float = 0.35
    weak_dense_similarity: float = 0.50


def assess_evidence(
    evidence: list[Evidence],
    thresholds: SufficiencyThresholds,
    *,
    query_was_empty: bool = False,
) -> EvidenceAssessment:
    """Decide whether `evidence` supports attempting an answer.

    Never raises on empty input: "nothing was found" is an answer, and the
    caller needs the structured reason, not an exception.
    """
    if query_was_empty:
        return EvidenceAssessment(
            strength=EvidenceStrength.NONE,
            should_abstain=True,
            reason=AbstentionReason.EMPTY_QUERY,
            explanation="The query was empty, so no retrieval was attempted.",
        )

    if not evidence:
        return EvidenceAssessment(
            strength=EvidenceStrength.NONE,
            should_abstain=True,
            reason=AbstentionReason.NO_RESULTS,
            explanation=(
                "No indexed passage matched this query. This means the corpus "
                "does not cover the question, not that the answer is negative."
            ),
        )

    dense_scores = [e.dense_score for e in evidence if e.dense_score is not None]
    best_dense = max(dense_scores) if dense_scores else None
    best_rrf = max(e.rrf_score for e in evidence)

    gaps: list[str] = []
    for item in evidence:
        for gap in item.citation_gaps:
            if gap not in gaps:
                gaps.append(gap)

    # A result counts as strong if the dense retriever is confident about it,
    # or — where there is no dense score at all, as with a keyword-only hit —
    # if it cleared the fused-score floor.
    strong = sum(
        1
        for e in evidence
        if (e.dense_score is not None and e.dense_score >= thresholds.weak_dense_similarity)
        or (e.dense_score is None and e.rrf_score >= thresholds.min_rrf_score and e.rrf_score > 0)
    )

    # Passed explicitly rather than as **kwargs: a dict loses the per-field
    # types, so a typo or a wrong type would only surface at runtime.
    def _finish(
        *,
        strength: EvidenceStrength,
        should_abstain: bool,
        reason: AbstentionReason,
        explanation: str,
    ) -> EvidenceAssessment:
        return EvidenceAssessment(
            strength=strength,
            should_abstain=should_abstain,
            reason=reason,
            explanation=explanation,
            result_count=len(evidence),
            strong_count=strong,
            best_dense_score=best_dense,
            best_rrf_score=best_rrf,
            citation_gaps=tuple(gaps),
        )

    if len(evidence) < thresholds.min_results:
        return _finish(
            strength=EvidenceStrength.WEAK,
            should_abstain=True,
            reason=AbstentionReason.BELOW_MINIMUM_RESULTS,
            explanation=(
                f"Found {len(evidence)} passage(s); at least "
                f"{thresholds.min_results} are required to answer."
            ),
        )

    # Everything retrieved is below even the floor: related subject matter,
    # nothing that addresses the question.
    if best_dense is not None and best_dense < thresholds.min_dense_similarity:
        return _finish(
            strength=EvidenceStrength.NONE,
            should_abstain=True,
            reason=AbstentionReason.WEAK_EVIDENCE,
            explanation=(
                f"The closest passage scored {best_dense:.3f}, below the "
                f"{thresholds.min_dense_similarity:.3f} floor. Passages were "
                "returned but none appears to address the question."
            ),
        )

    if strong == 0:
        return _finish(
            strength=EvidenceStrength.WEAK,
            should_abstain=True,
            reason=AbstentionReason.WEAK_EVIDENCE,
            explanation=(
                "Passages were found on a related subject, but none scored "
                "highly enough to answer from. Partial evidence is reported "
                "rather than completed with anything not in the corpus."
            ),
        )

    return _finish(
        strength=EvidenceStrength.SUFFICIENT,
        should_abstain=False,
        reason=AbstentionReason.NONE,
        explanation=(
            f"{strong} of {len(evidence)} passage(s) scored above the strong-evidence "
            "threshold. This reflects topical match, not verified correctness."
        ),
    )
