"""Verifying that a claim is actually supported by its cited evidence.

This is the gate. Whatever a provider proposes — a deterministic extractor
today, an LLM later — nothing becomes a citable claim without passing through
here. The checks are deliberately mechanical rather than clever, because a
check that needs a model to run is a check that fails in the same way the
thing it is checking fails.

Three rules, in order of how much they matter:

1. **Every number and date in the claim must appear in a cited chunk.** This
   is the one that counts. An LLM that writes "the annual fee is 299 rupees"
   over evidence saying 199 is caught here, and no amount of fluent phrasing
   gets past it. A banking assistant's dangerous errors are numeric.

2. **Cited chunks must be in the retrieved set.** A provider cannot cite a
   chunk id it invented, or one belonging to another tenant — the retrieved
   set was already filtered in SQL, so membership in it *is* the authorisation
   check.

3. **A claim must cite something.** An uncited sentence is model knowledge by
   definition, and model knowledge about AU Bank's fees is exactly what this
   system must never emit.

What this does NOT do is verify that the claim's *prose* faithfully represents
the evidence. A claim could preserve every number and still misattribute them
("the fee for savings accounts is 199" where 199 is the card fee). Numeric
grounding plus the extractive provider's verbatim quoting covers that today;
a paraphrasing provider would need entailment checking, which is noted as a
limitation rather than pretended at.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from app.services.answers.base import Claim, DraftClaim, citation_from_evidence
from app.services.answers.facts import Fact, extract_facts
from app.services.retrieval.evidence import Evidence

__all__ = [
    "GroundingResult",
    "RejectionReason",
    "verify_claim",
]


class RejectionReason(str):
    """Why a draft was discarded. Plain strings; these reach an operator log."""

    NO_CITATIONS = "no_citations"
    UNKNOWN_CHUNK = "unknown_chunk"
    UNSUPPORTED_FACT = "unsupported_fact"
    EMPTY_TEXT = "empty_text"


@dataclass(frozen=True, slots=True)
class GroundingResult:
    supported: bool
    claim: Claim | None
    reason: str | None = None
    #: The specific fact that could not be found, for the operator log. Never
    #: returned to the caller — it would echo a fabricated figure back.
    detail: str | None = None


def _normalise_for_match(text: str) -> str:
    """Collapse formatting differences that do not change a number's value.

    `Rs 1,999.00`, `₹1999` and `1999 rupees` must all match evidence written
    any of those ways, so separators and currency marks are stripped and
    everything is lowercased. Digits themselves are never altered.
    """
    from app.services.answers.facts import normalise_digits

    lowered = normalise_digits(text).lower()
    # Strip thousands separators inside numbers, and trailing `.00`, so the
    # digit sequences compare directly.
    lowered = re.sub(r"(?<=\d),(?=\d)", "", lowered)
    lowered = re.sub(r"(?<=\d)\.0+\b", "", lowered)
    return lowered


def _fact_appears_in(fact: Fact, haystacks: list[str]) -> bool:
    """Whether `fact` is asserted by any of the cited chunks.

    Compared on the normalised *value*, not the raw string. Evidence saying
    "Rs 199" supports a Hindi claim saying "१९९ रुपये", which is the whole
    point of normalising digits before extraction.
    """
    for text in haystacks:
        for candidate in extract_facts(text):
            if fact.same_as(candidate):
                return True
    return False


def verify_claim(
    draft: DraftClaim,
    evidence_by_id: dict[uuid.UUID, Evidence],
) -> GroundingResult:
    """Check one draft against the evidence it cites."""
    text = draft.text.strip()
    if not text:
        return GroundingResult(False, None, RejectionReason.EMPTY_TEXT)

    if not draft.chunk_ids:
        return GroundingResult(
            False,
            None,
            RejectionReason.NO_CITATIONS,
            "the claim cited no evidence",
        )

    cited: list[Evidence] = []
    for chunk_id in draft.chunk_ids:
        found = evidence_by_id.get(chunk_id)
        if found is None:
            # Either invented, or belonging to evidence this caller never
            # retrieved. Both are disqualifying and indistinguishable here,
            # which is the safe way round.
            return GroundingResult(
                False,
                None,
                RejectionReason.UNKNOWN_CHUNK,
                f"cited chunk {chunk_id} was not in the retrieved set",
            )
        cited.append(found)

    haystacks = [item.content for item in cited]
    claimed_facts = extract_facts(text)

    for fact in claimed_facts:
        if not _fact_appears_in(fact, haystacks):
            return GroundingResult(
                False,
                None,
                RejectionReason.UNSUPPORTED_FACT,
                f"{fact.kind.value} {fact.raw!r} does not appear in the cited evidence",
            )

    verbatim = any(_normalise_for_match(text) in _normalise_for_match(h) for h in haystacks)

    return GroundingResult(
        True,
        Claim(
            text=text,
            citations=tuple(citation_from_evidence(item) for item in cited),
            facts=claimed_facts,
            aspect=draft.aspect,
            verbatim=verbatim,
        ),
    )
