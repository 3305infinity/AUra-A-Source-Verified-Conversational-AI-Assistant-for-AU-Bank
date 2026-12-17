"""Claim verification — the gate every provider output passes through.

The adversary this file models is a fluent LLM. It writes convincingly, cites
real documents, and occasionally states a number that is not in any of them.
Nothing about the prose gives it away; only the numeric check does.

So the tests here are mostly about **rejection**: a claim with an invented
fee, a claim citing a chunk that was never retrieved, a claim citing nothing
at all. Each must fail, and must fail without the fabricated figure travelling
back to the caller.

All content is synthetic and describes a fictional bank.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest

from app.services.answers.base import DraftClaim
from app.services.answers.grounding import RejectionReason, verify_claim
from app.services.retrieval.base import RetrievalMethod
from app.services.retrieval.evidence import Evidence

CHUNK_A = uuid.UUID("00000000-0000-0000-0000-00000000000a")
CHUNK_B = uuid.UUID("00000000-0000-0000-0000-00000000000b")
DOCUMENT = uuid.UUID("00000000-0000-0000-0000-0000000000d0")
OWNER = uuid.UUID("00000000-0000-0000-0000-0000000000e0")


def make_evidence(
    chunk_id: uuid.UUID,
    content: str,
    *,
    source_url: str | None = "https://testbank.invalid/fees",
    title: str | None = "Testbank Fees (synthetic)",
    effective: date | None = date(2026, 4, 1),
) -> Evidence:
    return Evidence(
        chunk_id=chunk_id,
        document_id=DOCUMENT,
        owner_id=OWNER,
        content=content,
        document_title=title,
        source_url=source_url,
        section_title="Annual Fees",
        effective_date=effective,
        retrieved_at=datetime(2026, 12, 1, tzinfo=UTC),
        dense_score=0.8,
        rrf_score=0.03,
        retrieved_by=(RetrievalMethod.DENSE,),
    )


@pytest.fixture
def evidence_map() -> dict[uuid.UUID, Evidence]:
    return {
        CHUNK_A: make_evidence(
            CHUNK_A, "The annual maintenance fee is 199 rupees plus applicable taxes."
        ),
        CHUNK_B: make_evidence(CHUNK_B, "Senior citizens aged 60 and above earn 7.5% per annum."),
    }


class TestAcceptance:
    def test_a_quoted_sentence_is_supported(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        draft = DraftClaim(
            text="The annual maintenance fee is 199 rupees plus applicable taxes.",
            chunk_ids=(CHUNK_A,),
        )
        result = verify_claim(draft, evidence_map)
        assert result.supported
        assert result.claim is not None
        assert result.claim.verbatim is True

    def test_a_paraphrase_keeping_the_number_is_supported(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        """Rewording is allowed. Changing the figure is not."""
        draft = DraftClaim(text="The fee comes to Rs 199.", chunk_ids=(CHUNK_A,))
        result = verify_claim(draft, evidence_map)
        assert result.supported
        assert result.claim is not None
        assert result.claim.verbatim is False

    def test_a_claim_with_no_numbers_is_supported_if_cited(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        draft = DraftClaim(text="A maintenance fee applies annually.", chunk_ids=(CHUNK_A,))
        assert verify_claim(draft, evidence_map).supported

    def test_multiple_citations_are_carried_through(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        draft = DraftClaim(
            text="The fee is 199 rupees and the rate is 7.5%.",
            chunk_ids=(CHUNK_A, CHUNK_B),
        )
        result = verify_claim(draft, evidence_map)
        assert result.supported
        assert result.claim is not None
        assert len(result.claim.citations) == 2

    def test_a_hindi_claim_over_english_evidence_is_supported(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        """`१९९ रुपये` and `199 rupees` are the same number. A translation
        must not be rejected for rendering digits in its own script."""
        draft = DraftClaim(text="वार्षिक शुल्क १९९ रुपये है।", chunk_ids=(CHUNK_A,))
        assert verify_claim(draft, evidence_map).supported

    def test_citation_metadata_is_copied_not_derived(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        draft = DraftClaim(text="The fee is 199 rupees.", chunk_ids=(CHUNK_A,))
        citation = verify_claim(draft, evidence_map).claim.citations[0]  # type: ignore[union-attr]
        assert citation.source_url == "https://testbank.invalid/fees"
        assert citation.effective_date == date(2026, 4, 1)
        assert citation.chunk_id == CHUNK_A


class TestRejection:
    def test_a_fabricated_fee_is_rejected(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        """The case that matters most. Fluent, cited, and wrong."""
        draft = DraftClaim(
            text="The annual maintenance fee is 299 rupees plus applicable taxes.",
            chunk_ids=(CHUNK_A,),
        )
        result = verify_claim(draft, evidence_map)
        assert not result.supported
        assert result.reason == RejectionReason.UNSUPPORTED_FACT
        assert result.claim is None

    def test_a_fabricated_rate_is_rejected(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        draft = DraftClaim(text="Senior citizens earn 9.9% per annum.", chunk_ids=(CHUNK_B,))
        assert not verify_claim(draft, evidence_map).supported

    def test_a_number_from_the_wrong_chunk_is_rejected(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        """Citing the rate document for a fee figure. Both numbers are real;
        the pairing is not."""
        draft = DraftClaim(text="The annual fee is 199 rupees.", chunk_ids=(CHUNK_B,))
        assert not verify_claim(draft, evidence_map).supported

    def test_an_uncited_claim_is_rejected(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        """An uncited sentence is model knowledge by definition."""
        draft = DraftClaim(text="The annual fee is 199 rupees.", chunk_ids=())
        result = verify_claim(draft, evidence_map)
        assert not result.supported
        assert result.reason == RejectionReason.NO_CITATIONS

    def test_an_unknown_chunk_id_is_rejected(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        """Covers both a hallucinated id and a reference to another tenant's
        content: the retrieved set was already tenant-filtered, so membership
        in it is the authorisation check."""
        draft = DraftClaim(text="The annual fee is 199 rupees.", chunk_ids=(uuid.uuid4(),))
        result = verify_claim(draft, evidence_map)
        assert not result.supported
        assert result.reason == RejectionReason.UNKNOWN_CHUNK

    def test_one_bad_citation_rejects_the_whole_claim(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        """Partial credit would let an invented id ride along with a real one."""
        draft = DraftClaim(text="The annual fee is 199 rupees.", chunk_ids=(CHUNK_A, uuid.uuid4()))
        assert not verify_claim(draft, evidence_map).supported

    def test_an_empty_claim_is_rejected(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        draft = DraftClaim(text="   ", chunk_ids=(CHUNK_A,))
        assert not verify_claim(draft, evidence_map).supported

    def test_a_fabricated_date_is_rejected(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        draft = DraftClaim(text="This took effect on 2020-01-01.", chunk_ids=(CHUNK_A,))
        assert not verify_claim(draft, evidence_map).supported

    def test_the_fabricated_value_is_not_echoed_to_the_caller(self, evidence_map) -> None:  # type: ignore[no-untyped-def]
        """`detail` is for the operator log. Returning a rejected claim's
        figure to a client would put the fabricated number back on screen."""
        draft = DraftClaim(text="The fee is 299 rupees.", chunk_ids=(CHUNK_A,))
        result = verify_claim(draft, evidence_map)
        assert result.claim is None
        assert result.detail is not None and "299" in result.detail


class TestCitationGaps:
    def test_a_missing_url_is_named_not_invented(self) -> None:
        evidence = {CHUNK_A: make_evidence(CHUNK_A, "The fee is 199 rupees.", source_url=None)}
        claim = verify_claim(
            DraftClaim(text="The fee is 199 rupees.", chunk_ids=(CHUNK_A,)), evidence
        ).claim
        assert claim is not None
        assert claim.citations[0].source_url is None
        assert "source_url" in claim.citation_gaps

    def test_a_missing_effective_date_is_reported_as_unavailable(self) -> None:
        """Never substituted with the fetch time: when we downloaded a page
        says nothing about when its terms took effect."""
        evidence = {CHUNK_A: make_evidence(CHUNK_A, "The fee is 199 rupees.", effective=None)}
        claim = verify_claim(
            DraftClaim(text="The fee is 199 rupees.", chunk_ids=(CHUNK_A,)), evidence
        ).claim
        assert claim is not None
        assert claim.citations[0].effective_date is None
        assert claim.citations[0].retrieved_at is not None
        assert "effective_date" in claim.citation_gaps
