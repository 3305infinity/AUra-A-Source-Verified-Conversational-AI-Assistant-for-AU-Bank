"""Indian digit grouping, and the digits surviving it.

The demo showed the inconsistency in one screenshot: the sentence read
`5,000,000.00` while the card beneath it read `₹50,00,000.00`. Same figure,
Western grouping in one place and Indian in the other.

The grouping itself is the easy part. The property worth testing is that it
is a *string* operation — an instalment is a figure a customer may act on, so
nothing here may re-round it, drop a trailing zero, or route it through a
float on the way to a comma.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.assistant.calculators.formatting import indian_group, rupees


class TestGrouping:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("0", "0"),
            ("199", "199"),
            ("1000", "1,000"),
            ("99999", "99,999"),
            ("100000", "1,00,000"),
            ("5000000", "50,00,000"),
            ("107469.50", "1,07,469.50"),
            ("1234567890", "1,23,45,67,890"),
        ],
    )
    def test_three_then_pairs(self, value: str, expected: str) -> None:
        assert indian_group(Decimal(value)) == expected

    def test_a_negative_keeps_its_sign(self) -> None:
        assert indian_group(Decimal("-5000000")) == "-50,00,000"

    def test_it_matches_the_frontend_convention(self) -> None:
        # `apps/web/src/lib/money.ts` implements the same rule for the same
        # figures. If these two ever disagree the card and the sentence above
        # it disagree, which is the defect this exists to close.
        assert indian_group(Decimal("5000000")) == "50,00,000"
        assert indian_group(Decimal("107469.50")) == "1,07,469.50"
        assert indian_group(Decimal("9007199254740993")) == "9,00,71,99,25,47,40,993"


class TestTheDigitsAreNotTouched:
    def test_trailing_zeros_survive(self) -> None:
        # `644817.00` must not become `644817.0` or `644817`. The backend
        # already decided the precision; this only adds commas.
        assert indian_group(Decimal("644817.00")) == "6,44,817.00"
        assert indian_group(Decimal("10746.50")) == "10,746.50"

    def test_precision_beyond_a_float_survives(self) -> None:
        # 2^53 is 9007199254740992. Anything that went through a float would
        # round at or before here.
        assert indian_group(Decimal("9007199254740993")).replace(",", "") == ("9007199254740993")

    @pytest.mark.parametrize(
        "value", ["0.01", "1.23456789012345678901234567890", "999999999999999999999"]
    )
    def test_removing_the_commas_returns_the_input(self, value: str) -> None:
        assert indian_group(Decimal(value)).replace(",", "") == value

    def test_something_it_cannot_parse_is_returned_unchanged(self) -> None:
        for odd in ["", "N/A", "1e5", "approximately 199", "12."]:
            assert indian_group(odd) == odd


class TestRupees:
    def test_a_parsed_figure_gets_the_sign(self) -> None:
        assert rupees(Decimal("5000000")) == "₹50,00,000"
        assert rupees(Decimal("107469.50")) == "₹1,07,469.50"

    def test_an_unparseable_value_does_not(self) -> None:
        # A currency sign is an assertion about what a number means. Putting
        # one on text this could not read would be making that assertion
        # without grounds.
        assert rupees("approximately 199") == "approximately 199"
        assert rupees("N/A") == "N/A"
