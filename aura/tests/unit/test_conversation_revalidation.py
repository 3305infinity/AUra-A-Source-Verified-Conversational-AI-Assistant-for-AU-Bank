"""The claim-by-claim decision, without a database.

`tests/integration/test_conversation_replay.py` proves the whole path: answer
out of a corpus, store the turn, take the corpus away, see what the transcript
says. These tests pin the branch it rests on, where a round trip would only
obscure which case is being exercised.

The interesting case is the middle one. An answer with three claims, two of
them still grounded, is neither fine nor withheld — it has to come back
shorter, honestly labelled, with the count of what went. Returning it intact
would replay unsupported text; withholding it whole would throw away two
claims that are still true.
"""

from __future__ import annotations

import uuid

from app.schemas.answer import AnswerRead, CitationRead, ClaimRead
from app.schemas.assistant import AssistantResponse
from app.schemas.conversation import EvidenceStatus
from app.services.answers.base import AnswerState, Language
from app.services.assistant.intent import Intent
from app.services.conversations.revalidation import (
    cited_chunk_ids,
    revalidate_response,
)

ALIVE = uuid.uuid4()
GONE = uuid.uuid4()


def _citation(chunk_id: uuid.UUID) -> CitationRead:
    return CitationRead(
        chunk_id=chunk_id,
        document_id=uuid.uuid4(),
        document_title="Fixture Bank Schedule of Charges (synthetic)",
        document_filename="charges.html",
        document_version=1,
        source_id=uuid.uuid4(),
        source_version_id=uuid.uuid4(),
        source_url="https://fixture-bank.internal/schedule-of-charges",
        section_title="Annual fees",
        page_number=None,
        effective_date=None,
        retrieved_at=None,
        indexed_at=None,
        missing_fields=[],
    )


def _claim(text: str, *chunk_ids: uuid.UUID) -> ClaimRead:
    return ClaimRead(
        text=text,
        citations=[_citation(cid) for cid in chunk_ids],
        aspect=None,
        verbatim=True,
        facts=[],
    )


def _response(*claims: ClaimRead, answer: bool = True) -> AssistantResponse:
    return AssistantResponse(
        question="What are the fees and charges?",
        intent=Intent.FAQ,
        route_reason="faq_default",
        status="completed",
        message="Stored prose from the original turn.",
        notes=[],
        answer=(
            AnswerRead(
                state=AnswerState.ANSWERED,
                text=" ".join(claim.text for claim in claims),
                claims=list(claims),
                language=Language.ENGLISH,
                provider="extractive",
                model_name=None,
                conflicts=[],
                unanswered_aspects=[],
                limitations=[],
                rejected_claim_count=0,
            )
            if answer
            else None
        ),
    )


class TestEverythingStillGrounded:
    def test_an_untouched_answer_is_replayed_unchanged(self) -> None:
        response = _response(_claim("A fee of 199 rupees applies.", ALIVE))

        verdict = revalidate_response(response, {ALIVE})

        assert verdict.status is EvidenceStatus.SUPPORTED
        assert verdict.withheld_claims == 0
        # Identity, not equality: an unchanged answer must not be rebuilt.
        assert verdict.response is response

    def test_a_claim_citing_several_live_chunks_survives(self) -> None:
        other = uuid.uuid4()
        response = _response(_claim("Two sources agree.", ALIVE, other))

        verdict = revalidate_response(response, {ALIVE, other})

        assert verdict.status is EvidenceStatus.SUPPORTED


class TestNothingLeftStanding:
    def test_the_whole_response_is_withheld_not_just_its_claims(self) -> None:
        # An answer left with an empty claim list still reports
        # `state="answered"`. Anything that checks the state rather than
        # counting claims would draw it as a successful answer, which is the
        # failure this module exists to stop.
        response = _response(_claim("Example Bank charges 123 sample-rupees.", GONE))

        verdict = revalidate_response(response, set())

        assert verdict.status is EvidenceStatus.WITHHELD
        assert verdict.response is None
        assert verdict.withheld_claims == 1

    def test_one_dead_citation_sinks_its_claim_even_beside_a_live_one(self) -> None:
        # `all`, not `any`. A claim resting on two documents asserts both; if
        # one is withdrawn the claim is no longer the statement that was
        # verified, and half-supported is not supported.
        response = _response(_claim("Both documents say so.", ALIVE, GONE))

        verdict = revalidate_response(response, {ALIVE})

        assert verdict.status is EvidenceStatus.WITHHELD

    def test_a_claim_with_no_citations_at_all_is_withheld(self) -> None:
        # Not an oversight. An uncited claim cannot be shown to rest on
        # authorised evidence, which is the exact property being checked.
        response = _response(_claim("An unsourced assertion."))

        verdict = revalidate_response(response, {ALIVE})

        assert verdict.status is EvidenceStatus.WITHHELD


class TestPartiallyWithheld:
    def test_surviving_claims_are_kept_and_the_rest_counted(self) -> None:
        response = _response(
            _claim("A fee of 199 rupees applies.", ALIVE),
            _claim("Example Bank charges 123 sample-rupees.", GONE),
            _claim("A minimum balance of 5,000 rupees applies.", ALIVE),
        )

        verdict = revalidate_response(response, {ALIVE})

        assert verdict.status is EvidenceStatus.PARTIALLY_WITHHELD
        assert verdict.withheld_claims == 1
        assert verdict.response is not None
        assert verdict.response.answer is not None
        texts = [claim.text for claim in verdict.response.answer.claims]
        assert texts == [
            "A fee of 199 rupees applies.",
            "A minimum balance of 5,000 rupees applies.",
        ]

    def test_the_stored_response_is_not_mutated(self) -> None:
        # The input was parsed from a stored payload and may be shared. A
        # mutation here would corrupt a caller's copy and, worse, make the
        # second revalidation of the same object disagree with the first.
        response = _response(
            _claim("Kept.", ALIVE),
            _claim("Dropped.", GONE),
        )

        revalidate_response(response, {ALIVE})

        assert response.answer is not None
        assert len(response.answer.claims) == 2

    def test_the_answer_text_is_left_alone(self) -> None:
        # Request AD §C: presentation may be fixed, evidence may not be
        # rewritten. Regenerating `text` from the surviving claims would be
        # this module inventing prose, so the stored text stands and the
        # claim list is what narrows.
        response = _response(
            _claim("Kept.", ALIVE),
            _claim("Dropped.", GONE),
        )

        verdict = revalidate_response(response, {ALIVE})

        assert verdict.response is not None
        assert verdict.response.answer is not None
        assert verdict.response.answer.text == "Kept. Dropped."


class TestTurnsWithNoClaimsToCheck:
    def test_a_response_with_no_answer_passes_through(self) -> None:
        # A refusal, a handoff, an EMI calculation. There is no evidence to
        # revalidate, and calling it withheld would hide a turn that is still
        # entirely true.
        response = _response(answer=False)

        verdict = revalidate_response(response, set())

        assert verdict.status is EvidenceStatus.NOT_APPLICABLE
        assert verdict.response is response

    def test_an_abstention_with_zero_claims_passes_through(self) -> None:
        response = _response()

        verdict = revalidate_response(response, set())

        assert verdict.status is EvidenceStatus.NOT_APPLICABLE
        assert verdict.response is response

    def test_a_user_turn_passes_through(self) -> None:
        verdict = revalidate_response(None, set())

        assert verdict.status is EvidenceStatus.NOT_APPLICABLE
        assert verdict.response is None


class TestCitedChunkIds:
    def test_it_collects_across_claims_and_deduplicates(self) -> None:
        response = _response(
            _claim("One.", ALIVE),
            _claim("Two.", ALIVE, GONE),
        )

        assert cited_chunk_ids(response) == {ALIVE, GONE}

    def test_a_turn_with_no_answer_cites_nothing(self) -> None:
        assert cited_chunk_ids(_response(answer=False)) == set()
        assert cited_chunk_ids(None) == set()
