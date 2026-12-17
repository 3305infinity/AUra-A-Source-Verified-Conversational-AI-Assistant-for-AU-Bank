"""Numeric and date extraction.

Everything downstream — grounding, conflict detection, number preservation
across languages — compares facts rather than strings, so a gap here becomes a
silent gap in all three. The cases below are the ones where a naive
implementation gets it wrong.

All content is synthetic and describes a fictional bank.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services.answers.facts import (
    Fact,
    FactKind,
    extract_facts,
    normalise_digits,
)


def kinds(text: str) -> list[FactKind]:
    return [f.kind for f in extract_facts(text)]


def values(text: str, kind: FactKind) -> list[float]:
    return [f.value for f in extract_facts(text) if f.kind is kind and f.value is not None]


class TestMoney:
    @pytest.mark.parametrize(
        "text",
        [
            "The fee is Rs 199.",
            "The fee is Rs. 199.",
            "The fee is INR 199.",
            "The fee is 199 rupees.",
            "The fee is 199 rupee.",
        ],
    )
    def test_currency_is_recognised_in_every_common_form(self, text: str) -> None:
        assert values(text, FactKind.MONEY) == [199.0]

    def test_thousands_separators_do_not_split_the_number(self) -> None:
        """`1,999` is one amount. Splitting it would yield 1 and 999."""
        assert values("A replacement card costs Rs 1,999.", FactKind.MONEY) == [1999.0]

    def test_trailing_decimals_are_preserved_as_value(self) -> None:
        assert values("The charge is Rs 1,999.50.", FactKind.MONEY) == [1999.5]

    def test_a_bare_number_is_not_money(self) -> None:
        """Without a currency marker there is nothing to say it is money."""
        assert FactKind.MONEY not in kinds("Clause 199 applies.")


class TestPercent:
    @pytest.mark.parametrize(
        "text",
        ["Interest is 7.5%.", "Interest is 7.5 percent.", "Interest is 7.5 per cent."],
    )
    def test_percent_is_recognised_in_every_common_form(self, text: str) -> None:
        assert values(text, FactKind.PERCENT) == [7.5]

    def test_a_percent_is_not_also_counted_as_something_else(self) -> None:
        """The more specific pattern claims the digits first."""
        assert kinds("Interest is 7.5% per annum.") == [FactKind.PERCENT]


class TestDuration:
    def test_units_are_normalised_to_days(self) -> None:
        """So 12 months and 365 days are comparable at all."""
        assert values("Locked for 12 months.", FactKind.DURATION) == [360.0]
        assert values("Locked for 1 year.", FactKind.DURATION) == [365.0]
        assert values("Locked for 90 days.", FactKind.DURATION) == [90.0]


class TestAge:
    @pytest.mark.parametrize(
        "text",
        [
            "Customers aged 60 and above.",
            "Customers 60 years of age.",
            "Customers 60 years or above.",
        ],
    )
    def test_age_is_recognised(self, text: str) -> None:
        assert values(text, FactKind.AGE) == [60.0]


class TestDates:
    def test_iso_dates(self) -> None:
        facts = [f for f in extract_facts("Effective 2026-04-01.") if f.kind is FactKind.DATE]
        assert facts[0].date_value == date(2026, 4, 1)

    def test_long_form_dates(self) -> None:
        facts = [f for f in extract_facts("Effective 1 April 2026.") if f.kind is FactKind.DATE]
        assert facts[0].date_value == date(2026, 4, 1)

    def test_slash_dates_are_read_day_first(self) -> None:
        """Indian convention. Month-first would shift the date by months, and
        effective dates decide which policy applies."""
        facts = [f for f in extract_facts("Effective 01/04/2026.") if f.kind is FactKind.DATE]
        assert facts[0].date_value == date(2026, 4, 1)

    def test_an_impossible_date_is_not_a_fact(self) -> None:
        """31 February is not a date, so it is dropped rather than guessed at."""
        assert [f for f in extract_facts("Effective 31/02/2026.") if f.kind is FactKind.DATE] == []


class TestDevanagari:
    def test_devanagari_digits_normalise_to_ascii(self) -> None:
        assert normalise_digits("१९९") == "199"
        assert normalise_digits("७.५") == "7.5"

    def test_hindi_currency_is_extracted(self) -> None:
        """Without this a Hindi passage's figures are invisible to grounding,
        and a Hindi answer could state any number unchecked."""
        assert values("वार्षिक शुल्क १९९ रुपये है।", FactKind.MONEY) == [199.0]

    def test_hindi_percent_is_extracted(self) -> None:
        assert values("ब्याज दर ७.५ प्रतिशत है।", FactKind.PERCENT) == [7.5]

    def test_a_hindi_figure_equals_its_english_equivalent(self) -> None:
        """The property the whole multilingual guarantee rests on."""
        hindi = extract_facts("शुल्क १९९ रुपये")[0]
        english = extract_facts("fee of Rs 199")[0]
        assert hindi.same_as(english)


class TestComparison:
    def test_different_kinds_never_match(self) -> None:
        """7.5% and 7.5 months are not the same assertion."""
        percent = Fact(kind=FactKind.PERCENT, value=7.5)
        duration = Fact(kind=FactKind.DURATION, value=7.5)
        assert not percent.same_as(duration)

    def test_close_but_distinct_rates_do_not_match(self) -> None:
        """7.25% and 7.26% are different rates and both are real."""
        assert not Fact(FactKind.PERCENT, 7.25).same_as(Fact(FactKind.PERCENT, 7.26))

    def test_formatting_differences_do_match(self) -> None:
        assert extract_facts("Rs 1,999.00")[0].same_as(extract_facts("1999 rupees")[0])


class TestMixedText:
    def test_a_sentence_with_several_kinds_yields_each_once(self) -> None:
        facts = extract_facts(
            "A deposit closed before 180 days attracts a penalty of 1 per cent, "
            "and the fee is Rs 250."
        )
        assert {f.kind for f in facts} == {
            FactKind.DURATION,
            FactKind.PERCENT,
            FactKind.MONEY,
        }

    def test_empty_text_yields_nothing(self) -> None:
        assert extract_facts("") == ()
        assert extract_facts("   ") == ()

    def test_text_with_no_numbers_yields_nothing(self) -> None:
        assert extract_facts("Branches are open on weekdays.") == ()
