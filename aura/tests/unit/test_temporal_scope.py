"""The future-period guard.

The behaviour being pinned: a question naming a year later than the current
one is recognised, and the ordinary banking questions that merely *sound*
future-tense are not. A false positive puts a caveat on an answer that did
not need one, so the negative cases carry as much weight here as the
positive ones.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services.answers.messages import MessageKey, for_language
from app.services.answers.base import Language
from app.services.answers.temporal import future_period_mentioned

TODAY = date(2026, 12, 20)


class TestFutureYearDetected:
    @pytest.mark.parametrize(
        "question,expected",
        [
            ("What will be the exact debit card charge in 2030?", 2030),
            ("debit card charge in 2027", 2027),
            ("Will the AMB requirement change by 2031?", 2031),
            # The latest one wins: the answer should name the furthest period
            # the reader asked about.
            ("Compare the 2028 and 2035 charges", 2035),
            # Devanagari and Latin-script Hindi use the same digits.
            ("2030 में डेबिट कार्ड शुल्क कितना होगा?", 2030),
            ("2030 mein debit card charge kitna hoga?", 2030),
        ],
    )
    def test_returns_the_year(self, question: str, expected: int) -> None:
        assert future_period_mentioned(question, today=TODAY) == expected


class TestNotFlagged:
    @pytest.mark.parametrize(
        "question",
        [
            # The present year is not a future period.
            "What are the 2026 charges?",
            # Past years are the documents' own territory.
            "What were the charges in 2024?",
            "Has anything changed since 2019?",
            # No year at all. "will" alone must never fire: this is a question
            # about a rule that is already published.
            "Will I be charged if I close the account?",
            "What will the annual fee be?",
            "next year",
            "in future",
            "What are the charges for a debit card?",
            "",
            # Figures that are not years. An amount, a tenure and an account
            # number fragment must not be read as one.
            "Is the fee INR 1399 or INR 1499?",
            "What happens after 3650 days?",
            "My reference is 20301234",
            "Account ending 2030456",
        ],
    )
    def test_returns_none(self, question: str) -> None:
        assert future_period_mentioned(question, today=TODAY) is None


class TestClockIsReadAtCallTime:
    def test_a_year_stops_being_future_once_it_arrives(self) -> None:
        question = "What will the charge be in 2030?"
        assert future_period_mentioned(question, today=date(2029, 12, 31)) == 2030
        # Same question, asked a day later, is about the current year.
        assert future_period_mentioned(question, today=date(2030, 1, 1)) is None


class TestTheDisclosureItself:
    @pytest.mark.parametrize("language", list(Language))
    def test_names_the_year_and_declines_to_give_a_figure(self, language: Language) -> None:
        message = for_language(MessageKey.FUTURE_PERIOD_NOT_ESTABLISHED, language).format(
            year=2030
        )
        assert "2030" in message
        # Every translation must be a real sentence, not a key echoed back.
        assert len(message) > 60
        assert "{year}" not in message

    def test_english_says_it_cannot_be_confirmed(self) -> None:
        message = for_language(
            MessageKey.FUTURE_PERIOD_NOT_ESTABLISHED, Language.ENGLISH
        ).format(year=2030)
        assert "cannot be confirmed" in message
        assert "currently available published documents" in message
