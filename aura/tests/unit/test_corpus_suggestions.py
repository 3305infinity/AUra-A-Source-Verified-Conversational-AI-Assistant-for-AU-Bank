"""Tests for corpus status and verified starter questions.

The module exists to stop the welcome screen offering questions the corpus
cannot answer, so the tests concentrate on the two ways that promise can
break: a heading that should never have become a chip, and a chip that
survives verification it should have failed.
"""

from __future__ import annotations

import uuid

import pytest

from app.services.corpus.suggestions import (
    CorpusState,
    SuggestionService,
    _Candidate,
    clear_suggestion_cache,
    normalise_heading,
    question_for,
)
from app.services.retrieval.base import RetrievalError
from app.services.retrieval.evidence import AbstentionReason, EvidenceStrength


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    clear_suggestion_cache()


class _Assessment:
    def __init__(self, should_abstain: bool) -> None:
        self.should_abstain = should_abstain
        self.reason = (
            AbstentionReason.NO_RESULTS if should_abstain else AbstentionReason.NONE
        )
        self.strength = (
            EvidenceStrength.NONE if should_abstain else EvidenceStrength.SUFFICIENT
        )


class _Result:
    def __init__(self, should_abstain: bool) -> None:
        self.assessment = _Assessment(should_abstain)


class FakeRetrieval:
    """Answers each query with a scripted abstain/not-abstain decision."""

    def __init__(self, *, abstain_for: set[str] | None = None, error: bool = False):
        self._abstain_for = abstain_for or set()
        self._error = error
        self.queries: list[str] = []

    async def retrieve(self, request, owner_id):
        self.queries.append(request.query)
        if self._error:
            raise RetrievalError("embedding provider is down")
        return _Result(request.query in self._abstain_for)


def _service(retrieval: FakeRetrieval, **kwargs: object) -> SuggestionService:
    # `session` and `settings` are unused on the `_verify` path: it either
    # uses the injected retrieval or builds one, and here one is injected.
    return SuggestionService(
        session=None,  # type: ignore[arg-type]
        settings=None,  # type: ignore[arg-type]
        retrieval=retrieval,  # type: ignore[arg-type]
        **kwargs,  # type: ignore[arg-type]
    )


def _candidate(label: str, weight: int = 1) -> _Candidate:
    return _Candidate(
        text=question_for(label),
        label=label,
        source_title="AU Bank Schedule of Charges",
        source_url="https://www.au.bank.in/charges",
        weight=weight,
    )


class TestHeadingsThatShouldNotBecomeChips:
    """`normalise_heading` rejects rather than repairs."""

    @pytest.mark.parametrize(
        "raw",
        [
            None,
            "",
            "   ",
            "A",  # too short
            "12",  # no letters
            "4.",  # numbering only
            "-",
            "   \n  ",
            "x" * 200,  # a paragraph that lost its markup
        ],
    )
    def test_non_topical_input_is_rejected(self, raw: str | None) -> None:
        assert normalise_heading(raw) is None

    @pytest.mark.parametrize(
        "raw", ["Contents", "table of contents", "DISCLAIMER", "Annexure", "Page"]
    )
    def test_boilerplate_headings_are_rejected(self, raw: str) -> None:
        """These are real text but name no topic a customer would ask about."""
        assert normalise_heading(raw) is None


class TestHeadingsAreCleanedNotGuessed:
    def test_section_numbering_is_stripped(self) -> None:
        assert normalise_heading("1. Savings Account") == "Savings Account"

    def test_multi_level_numbering_is_stripped(self) -> None:
        assert normalise_heading("2.1 Eligibility") == "Eligibility"
        assert normalise_heading("2.1.3 Eligibility") == "Eligibility"

    def test_lettered_markers_are_stripped(self) -> None:
        assert normalise_heading("(a) Annual Fees") == "Annual Fees"

    def test_a_leading_number_that_is_part_of_the_topic_survives(self) -> None:
        """A looser marker pattern offers "Tell me about hour banking."."""
        assert normalise_heading("24 hour banking") == "24 hour banking"
        assert normalise_heading("5 year fixed deposit") == "5 year fixed deposit"

    def test_bullets_are_stripped(self) -> None:
        assert normalise_heading("- Annual Fees") == "Annual Fees"

    def test_trailing_punctuation_is_stripped(self) -> None:
        assert normalise_heading("Annual Fees:") == "Annual Fees"

    def test_newlines_inside_a_pdf_heading_collapse(self) -> None:
        assert normalise_heading("Schedule\n  of   Charges") == "Schedule of Charges"

    def test_shouting_pdf_headings_are_softened(self) -> None:
        """An all-caps heading would shout from the welcome screen."""
        assert normalise_heading("SCHEDULE OF CHARGES") == "Schedule of charges"

    def test_existing_mixed_case_is_preserved(self) -> None:
        """Only all-caps is folded, so real capitalisation is never destroyed."""
        assert normalise_heading("Annual Fees") == "Annual Fees"

    def test_devanagari_heading_survives(self) -> None:
        assert normalise_heading("वार्षिक शुल्क") == "वार्षिक शुल्क"


class TestTheQuestionAssertsNothing:
    def test_question_contains_no_figure_or_claim(self) -> None:
        text = question_for("Annual Fees")
        assert text == "Tell me about Annual Fees."
        # The frame must not smuggle in a fact for the user to accept.
        assert "Rs" not in text and "%" not in text

    def test_awkward_headings_still_produce_grammatical_text(self) -> None:
        """The reason for one fixed frame instead of per-heading grammar."""
        assert question_for("Savings Account") == "Tell me about Savings Account."
        assert question_for("Eligibility") == "Tell me about Eligibility."


class TestOnlyAnswerableChipsSurvive:
    async def test_a_candidate_the_corpus_cannot_answer_is_dropped(self) -> None:
        """The exact defect this module was written to remove."""
        dead = question_for("FD Interest Rates")
        retrieval = FakeRetrieval(abstain_for={dead})
        service = _service(retrieval)

        kept = await service._verify(
            [_candidate("FD Interest Rates"), _candidate("Annual Fees")],
            uuid.uuid4(),
        )

        assert [s.label for s in kept] == ["Annual Fees"]

    async def test_every_returned_chip_was_actually_retrieved(self) -> None:
        retrieval = FakeRetrieval()
        service = _service(retrieval)

        kept = await service._verify([_candidate("Annual Fees")], uuid.uuid4())

        assert [s.text for s in kept] == retrieval.queries

    async def test_verification_stops_once_enough_chips_pass(self) -> None:
        """A corpus answering the first N must not pay for every candidate."""
        retrieval = FakeRetrieval()
        service = _service(retrieval, suggestion_count=2)

        kept = await service._verify(
            [_candidate(f"Topic {i}") for i in range(10)], uuid.uuid4()
        )

        assert len(kept) == 2
        assert len(retrieval.queries) == 2

    async def test_a_broken_embedding_provider_yields_no_chips(self) -> None:
        """Returning the unverified list here is the bug, not the fallback."""
        service = _service(FakeRetrieval(error=True))

        kept = await service._verify([_candidate("Annual Fees")], uuid.uuid4())

        assert kept == []

    async def test_no_candidates_means_no_retrieval_calls(self) -> None:
        retrieval = FakeRetrieval()
        kept = await _service(retrieval)._verify([], uuid.uuid4())

        assert kept == []
        assert retrieval.queries == []

    async def test_provenance_is_carried_onto_the_chip(self) -> None:
        """A user can see suggestions track documents, not a catalogue."""
        kept = await _service(FakeRetrieval())._verify(
            [_candidate("Annual Fees")], uuid.uuid4()
        )

        assert kept[0].source_title == "AU Bank Schedule of Charges"
        assert kept[0].source_url == "https://www.au.bank.in/charges"


class TestCorpusStateNamesTheDifference:
    """`awaiting_content` and `indexed_without_suggestions` need different fixes."""

    def test_states_are_distinct(self) -> None:
        assert CorpusState.AWAITING_CONTENT != CorpusState.INDEXED_WITHOUT_SUGGESTIONS
        assert CorpusState.READY.value == "ready"
