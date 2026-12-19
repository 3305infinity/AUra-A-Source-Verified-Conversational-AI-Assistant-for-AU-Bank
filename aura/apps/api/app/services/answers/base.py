"""Answer-generation types and the provider interface.

The shape of this module encodes one decision: **a provider proposes, the
service disposes.** A provider returns `DraftClaim`s — text plus the chunk ids
it believes support that text — and has no way to emit a finished answer. Every
draft passes through grounding verification before it becomes a `Claim`, and a
draft whose numbers do not appear in its cited evidence is dropped.

That separation is what makes the safety properties hold for a provider nobody
has written yet. A future LLM provider cannot bypass the check, because it
cannot construct a `Claim` — it can only hand over drafts and have them
rejected.

`Citation` fields are read from stored rows and are `None` when absent. In
particular `effective_date` is never filled in from `retrieved_at`: when we
fetched a document says nothing about when its terms took effect, and
substituting one for the other would manufacture a policy date that no
document states.
"""

from __future__ import annotations

import enum
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime

from app.services.answers.facts import Fact
from app.services.answers.presentation import begins_mid_sentence, is_truncated
from app.services.retrieval.evidence import Evidence

__all__ = [
    "AnswerError",
    "AnswerProvider",
    "AnswerProviderUnavailableError",
    "AnswerState",
    "Citation",
    "Claim",
    "ConflictReport",
    "DraftAnswer",
    "DraftClaim",
    "GeneratedAnswer",
    "Language",
    "citation_from_evidence",
]


class AnswerState(str, enum.Enum):
    """What happened, in a form a caller can branch on.

    Six states rather than a boolean because the right client behaviour
    differs for each. `INSUFFICIENT_EVIDENCE` invites rephrasing;
    `CONFLICTING_EVIDENCE` needs a human to look at two documents;
    `OUT_OF_SCOPE` should not be retried at all.
    """

    ANSWERED = "answered"
    PARTIAL = "partial"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    OUT_OF_SCOPE = "out_of_scope"
    GENERATION_FAILED = "generation_failed"


class Language(str, enum.Enum):
    ENGLISH = "en"
    HINDI = "hi"
    #: Romanised Hindi, frequently mixed with English. A real register in
    #: Indian banking, and not the same thing as either parent.
    HINGLISH = "hi-latn"


class AnswerError(Exception):
    """Answer generation failed."""


class AnswerProviderUnavailableError(AnswerError):
    """The provider is absent, unconfigured or unreachable."""


@dataclass(frozen=True, slots=True)
class Citation:
    """Where one claim came from. Every field is read, never derived."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str | None = None
    #: What the file was saved as. Shown only when there is no title, and
    #: labelled as a filename when it is -- it identifies the document
    #: without claiming to be its name.
    document_filename: str | None = None
    document_version: int | None = None
    source_id: uuid.UUID | None = None
    source_version_id: uuid.UUID | None = None
    source_url: str | None = None
    section_title: str | None = None
    page_number: int | None = None
    #: When the terms took effect, per the document. `None` means the document
    #: does not state one. NEVER populated from `retrieved_at`.
    effective_date: date | None = None
    #: When we fetched the source page. Provenance for the fetch, not for
    #: the policy. Only a crawled version has one.
    retrieved_at: datetime | None = None
    #: When our copy was last written. Distinct from `retrieved_at`: that
    #: one is about the remote page, this one is about the index.
    indexed_at: datetime | None = None

    @property
    def missing_fields(self) -> tuple[str, ...]:
        """Citation metadata this source cannot supply, named rather than faked."""
        gaps = []
        if not self.source_url:
            gaps.append("source_url")
        if not self.document_title:
            gaps.append("document_title")
        if self.effective_date is None:
            gaps.append("effective_date")
        if self.section_title is None and self.page_number is None:
            gaps.append("location")
        return tuple(gaps)


def citation_from_evidence(evidence: Evidence) -> Citation:
    """Project retrieved evidence onto a citation.

    A pure field copy on purpose. If this ever needs to *compute* a field,
    that is the point at which a citation stops being a record of what was
    stored.
    """
    return Citation(
        chunk_id=evidence.chunk_id,
        document_id=evidence.document_id,
        document_title=evidence.document_title,
        document_filename=evidence.document_filename,
        document_version=evidence.document_version,
        source_id=evidence.source_id,
        source_version_id=evidence.source_version_id,
        source_url=evidence.source_url,
        section_title=evidence.section_title,
        page_number=evidence.page_number,
        effective_date=evidence.effective_date,
        retrieved_at=evidence.retrieved_at,
        indexed_at=evidence.indexed_at,
    )


@dataclass(frozen=True, slots=True)
class DraftClaim:
    """A provider's proposal. Not yet trusted, not yet citable."""

    text: str
    #: Chunks the provider says support this text. Verified before use; ids
    #: outside the retrieved set are discarded.
    chunk_ids: tuple[uuid.UUID, ...]
    #: Which part of a multi-part question this addresses, where the provider
    #: can tell. Used to decide what is still outstanding.
    aspect: str | None = None


@dataclass(frozen=True, slots=True)
class DraftAnswer:
    """Everything a provider returns."""

    claims: tuple[DraftClaim, ...]
    language: Language
    provider: str
    model_name: str | None = None
    #: Parts of the question the provider could not address from the evidence.
    #: Declared rather than guessed at.
    unanswered_aspects: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class Claim:
    """A verified statement with its own citations."""

    text: str
    citations: tuple[Citation, ...]
    #: Numbers and dates this claim asserts, each confirmed present in a cited
    #: chunk. Exposed so a caller can show what was checked.
    facts: tuple[Fact, ...] = field(default_factory=tuple)
    aspect: str | None = None
    #: Verbatim from a source document. True for the extractive provider,
    #: which quotes rather than composes; a paraphrasing provider sets False.
    verbatim: bool = True

    @property
    def continues_in_source(self) -> bool:
        """True when this claim stops mid-sentence.

        A quoted sentence can span a chunk boundary, so the half that was
        retrieved ends where the chunk did -- "Eligibility for an Everyday
        Savings account requires the applicant to" is a real example, quoted
        faithfully and visibly unfinished.

        Reported rather than repaired. Completing the sentence would mean
        generating text and then showing it under a citation, which is the
        one thing a grounded assistant must never do; dropping the claim
        would discard evidence the user asked for. So the reader is told the
        source continues and can follow the citation to read the rest.
        """
        return is_truncated(self.text)

    @property
    def continues_from_source(self) -> bool:
        """True when this claim starts part-way through a sentence.

        The mirror of `continues_in_source`, and it happens for the same
        reason at the other end of the chunk -- "nk waives the annual
        maintenance charge for account holders aged 60" is the tail of a
        sentence whose "Example Ba" stayed in the previous chunk.

        Reported for the same reason too. Restoring the missing head would be
        model-generated text under a citation.
        """
        return begins_mid_sentence(self.text)

    @property
    def citation_gaps(self) -> tuple[str, ...]:
        """Metadata missing across every citation on this claim."""
        gaps: list[str] = []
        for citation in self.citations:
            for gap in citation.missing_fields:
                if gap not in gaps:
                    gaps.append(gap)
        return tuple(gaps)


@dataclass(frozen=True, slots=True)
class ConflictReport:
    """Two or more approved sources that appear to disagree."""

    #: What disagrees: "fee", "interest rate", "tenure", …
    subject: str
    kind: str
    explanation: str
    #: The competing statements, each with its own citation, so a reader can
    #: go and look rather than take our word for which is right.
    claims: tuple[Claim, ...]
    #: True when the difference is explained by different effective periods.
    #: Reported, never used to pick a winner on its own.
    date_separated: bool = False


@dataclass(frozen=True, slots=True)
class GeneratedAnswer:
    """The finished, validated answer."""

    state: AnswerState
    #: Assembled from verified claims only. Empty unless the state is
    #: ANSWERED or PARTIAL.
    text: str
    claims: tuple[Claim, ...]
    language: Language
    provider: str
    model_name: str | None = None
    conflicts: tuple[ConflictReport, ...] = field(default_factory=tuple)
    #: Named explicitly so a partial answer says what is missing instead of
    #: leaving a reader to notice the gap.
    unanswered_aspects: tuple[str, ...] = field(default_factory=tuple)
    #: Caveats a caller should display: uncalibrated thresholds, citation
    #: gaps, claims dropped for lack of support.
    limitations: tuple[str, ...] = field(default_factory=tuple)
    #: Drafts discarded during verification. A non-zero count is a signal
    #: worth surfacing to an operator, not a detail to bury.
    rejected_claim_count: int = 0

    @property
    def is_answerable(self) -> bool:
        return self.state in {AnswerState.ANSWERED, AnswerState.PARTIAL}


class AnswerProvider(ABC):
    """Turns a question plus evidence into draft claims.

    Implementations must not consult outside knowledge. The contract is to
    select and arrange what is in `evidence`, and to say so when the evidence
    does not cover part of the question rather than filling the gap.
    """

    name: str = "base"

    @property
    def model_name(self) -> str | None:
        return None

    @abstractmethod
    async def draft(
        self,
        question: str,
        evidence: tuple[Evidence, ...],
        *,
        language: Language,
    ) -> DraftAnswer:
        """Propose claims. Raises `AnswerError` if generation fails."""

    @abstractmethod
    def is_ready(self) -> bool:
        """Whether drafting would work right now without further setup."""
