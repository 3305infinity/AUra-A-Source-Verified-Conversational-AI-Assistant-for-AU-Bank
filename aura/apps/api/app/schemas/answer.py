"""Answer-generation request and response schemas.

The response is shaped so a frontend can render citations **next to individual
claims** rather than as a bibliography at the bottom. Each claim carries its
own citation list, so a UI can show a footnote marker inline, open a panel for
one statement, or grey out a claim whose source lacks an effective date —
without re-deriving which source supported what.

As with retrieval, there is no `owner_id` and no way to supply evidence. The
tenant is the authenticated caller and the evidence comes from running
retrieval server-side; `extra="forbid"` turns an attempt at either into a 422
rather than a silently ignored field.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import Field

from app.schemas.common import AuraModel
from app.schemas.retrieval import EvidenceAssessmentRead, EvidenceRead
from app.services.answers.base import AnswerState, Language


class AnswerQuery(AuraModel):
    """A question to answer from the caller's corpus."""

    question: Annotated[str, Field(min_length=1, max_length=512)]
    #: Omit to detect from the question. An explicit value wins, because a
    #: user who chose Hindi in a UI meant it.
    language: Language | None = None
    #: Passages retrieval should consider. Bounded for the same reason the
    #: retrieval endpoint bounds it.
    top_k: Annotated[int | None, Field(ge=1, le=20)] = None
    #: When true, the full retrieved evidence is included alongside the
    #: answer. Off by default: the claims already carry their citations, and
    #: the evidence bodies make the payload several times larger.
    include_evidence: bool = False


class CitationRead(AuraModel):
    """Where one claim came from.

    Every field is read from a stored row. A `null` means the document does
    not supply it — in particular `effective_date` is never populated from
    `retrieved_at`, because when we fetched a page says nothing about when its
    terms took effect.

    ## Why the two newest fields default instead of being required

    This model is not only a response shape. It is also the shape a stored
    conversation payload is parsed back into, so adding a *required* field
    retroactively invalidates every turn written before it existed — and the
    failure is silent, because `stored_response` degrades an unparseable
    payload to `None` rather than erroring.

    That is not hypothetical. `document_filename` and `indexed_at` were added
    as required fields and made 124 of the 129 stored turns in the development
    database unreadable at a stroke. The transcript then fell through to the
    raw prose in `content`, which is the one path with no evidence check on
    it, so answers that submission mode had already withdrawn came back as
    plain text under a `completed` label.

    Any field added here from now on needs a default for the same reason. The
    live routes populate both explicitly, so the default only ever applies to
    history.
    """

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str | None
    #: The stored filename. Always present on a fresh citation, and shown only
    #: where there is no title -- labelled as a filename, because it is one.
    #: Null only on a turn stored before this field existed.
    document_filename: str | None = None
    document_version: int | None
    source_id: uuid.UUID | None
    source_version_id: uuid.UUID | None
    source_url: str | None
    section_title: str | None
    page_number: int | None
    effective_date: date | None
    #: When the source page was fetched. Only a crawled version has one.
    retrieved_at: datetime | None
    #: When our copy was last written. An uploaded document has this even
    #: though it has no `retrieved_at`. Null on a turn stored before this
    #: field existed.
    indexed_at: datetime | None = None
    #: Citation metadata this source cannot supply, named explicitly so a
    #: frontend can show "effective date unavailable" instead of nothing.
    missing_fields: list[str]


class ClaimRead(AuraModel):
    """One verified factual statement with its own citations."""

    text: str
    citations: list[CitationRead]
    #: Which part of a multi-part question this addresses, where known.
    aspect: str | None
    #: True when the text appears verbatim in a cited document. The
    #: `extractive` provider always quotes; a paraphrasing provider would not.
    verbatim: bool
    #: True when the quoted sentence stops mid-way, because it spanned a
    #: chunk boundary and only part of it was retrieved.
    #:
    #: A flag rather than a repair. Finishing the sentence would mean putting
    #: generated text under a citation; dropping the claim would discard
    #: evidence the reader asked for. Clients should show a "continues in the
    #: source" indicator and leave the text as it is.
    #:
    #: Defaults to `False` so a turn stored before this field existed still
    #: parses. See the note on `CitationRead`.
    continues_in_source: bool = False
    #: True when the quoted sentence starts mid-way, for the same reason at
    #: the opposite end of the chunk. Clients should show a leading indicator
    #: and, again, leave the text alone.
    #:
    #: Defaults to `False` for the same stored-turn reason.
    continues_from_source: bool = False
    #: Numbers and dates this claim asserts. Each was confirmed present in a
    #: cited chunk before the claim was accepted.
    facts: list[str]


class ConflictRead(AuraModel):
    """Approved sources that disagree, shown rather than resolved."""

    subject: str
    kind: str
    explanation: str
    claims: list[ClaimRead]
    #: True when the competing claims carry different effective dates. The
    #: later one is NOT assumed to win; which applies is a policy question.
    date_separated: bool


class AnswerRead(AuraModel):
    state: AnswerState
    text: str
    claims: list[ClaimRead]
    language: Language
    provider: str
    model_name: str | None
    conflicts: list[ConflictRead]
    #: What the question asked for that the evidence did not establish.
    #: Populated on a PARTIAL answer; never filled in by inference.
    unanswered_aspects: list[str]
    limitations: list[str]
    #: Generated statements discarded during verification. Non-zero means the
    #: provider proposed something the evidence did not support.
    rejected_claim_count: int


class AnswerResponse(AuraModel):
    question: str
    answer: AnswerRead
    #: Always present, so a caller can tell an abstention caused by no
    #: evidence from one caused by weak evidence.
    retrieval_assessment: EvidenceAssessmentRead
    #: Only when `include_evidence` was requested.
    evidence: list[EvidenceRead] | None = None
