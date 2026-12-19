"""Resolving follow-up references from conversation history.

The behaviour under test is the one Request T §3 names: "what about its
fees?" must become a question that retrieval can actually answer. The tests
that matter most are the ones asserting what is *not* used — an assistant's
previous claim, a product the user never mentioned, a turn from another
thread — because those are the ways a multi-turn assistant turns one mistake
into a sequence of them.
"""

from __future__ import annotations

import pytest

from app.services.assistant.history import (
    HistoryTurn,
    TurnRole,
    resolve_references,
    select_history,
)


def user(text: str) -> HistoryTurn:
    return HistoryTurn(role=TurnRole.USER, content=text)


def assistant(text: str) -> HistoryTurn:
    return HistoryTurn(role=TurnRole.ASSISTANT, content=text)


class TestFollowUpResolution:
    def test_a_pronoun_inherits_the_product_from_the_previous_question(self) -> None:
        history = (user("tell me about the credit card"), assistant("The credit card ..."))
        result = resolve_references("what about its fees?", history)

        assert result.referents == ("credit card",)
        assert "credit card" in result.question
        assert result.was_rewritten

    @pytest.mark.parametrize(
        "follow_up",
        [
            "what about its fees?",
            "what documents are required for it?",
            "are they charged annually?",
            "what about the tenure?",
            "iska charge kya hai?",
            "इसका शुल्क क्या है?",
        ],
    )
    def test_reference_forms_are_recognised(self, follow_up: str) -> None:
        history = (user("tell me about the home loan"),)
        result = resolve_references(follow_up, history)
        assert result.referents == ("home loan",)

    def test_a_comparison_follow_up_pulls_in_two_products(self) -> None:
        history = (
            user("what is the savings account minimum balance"),
            assistant("The savings account ..."),
            user("and the current account?"),
            assistant("The current account ..."),
        )
        result = resolve_references("compare it with the other one", history)

        # Newest first: the current account was the most recent topic.
        assert result.referents == ("current account", "savings account")

    def test_the_original_question_is_preserved_verbatim(self) -> None:
        history = (user("tell me about the gold loan"),)
        result = resolve_references("what about its fees?", history)

        assert result.original == "what about its fees?"
        assert result.question.startswith("what about its fees?")


class TestWhatIsDeliberatelyNotUsed:
    def test_a_product_named_only_by_the_assistant_is_never_a_referent(self) -> None:
        """The property that stops one wrong answer becoming several.

        The user asked about a locker. The assistant's reply wandered onto
        personal loans — wrongly, as happens. The follow-up "what are its
        charges?" must retrieve locker charges, because that is what the user
        was asking about; resolving from the assistant's text would retrieve
        personal loan charges and then ground a fresh, confident, wrong claim
        on top of the earlier error.
        """
        history = (
            user("tell me about the locker"),
            assistant("A personal loan has a processing fee of 2%."),
        )
        result = resolve_references("what are its charges?", history)

        assert result.referents == ("locker",)
        assert "personal loan" not in result.question

    def test_an_explicit_product_in_the_question_overrides_history(self) -> None:
        history = (user("tell me about the home loan"),)
        result = resolve_references("what are the credit card fees?", history)

        assert result.referents == ()
        assert not result.was_rewritten

    def test_a_reference_with_nothing_to_resolve_it_is_reported_not_guessed(self) -> None:
        history = (user("hello"), assistant("Hello."))
        result = resolve_references("what about its fees?", history)

        assert result.unresolved_reference is True
        assert result.referents == ()
        assert not result.was_rewritten

    def test_a_question_with_no_reference_is_left_alone(self) -> None:
        history = (user("tell me about the home loan"),)
        result = resolve_references("what is the fixed deposit interest rate?", history)

        assert not result.was_rewritten
        assert result.unresolved_reference is False

    def test_an_empty_history_resolves_nothing(self) -> None:
        result = resolve_references("what about its fees?", ())
        assert not result.was_rewritten
        assert result.referents == ()


class TestHistoryBounds:
    def test_only_the_most_recent_turns_are_kept(self) -> None:
        turns = tuple(user(f"question {index}") for index in range(20))
        kept = select_history(turns, max_turns=4, max_chars=10_000)

        assert len(kept) == 4
        assert kept[-1].content == "question 19"

    def test_the_character_budget_drops_oldest_turns_first(self) -> None:
        turns = (user("a" * 100), user("b" * 100), user("c" * 50))
        kept = select_history(turns, max_turns=10, max_chars=160)

        # 50 + 100 fits; adding the first 100 would exceed the budget.
        assert [turn.content[0] for turn in kept] == ["b", "c"]

    def test_turns_are_kept_whole_rather_than_truncated(self) -> None:
        """A half-truncated question can resolve to a product nobody named."""
        turns = (user("what is the credit card annual fee"),)
        kept = select_history(turns, max_turns=5, max_chars=10)

        assert kept == ()

    def test_zero_turns_disables_history_entirely(self) -> None:
        turns = (user("tell me about the credit card"),)
        assert select_history(turns, max_turns=0, max_chars=1000) == ()
