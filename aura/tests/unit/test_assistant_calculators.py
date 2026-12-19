"""Banking arithmetic.

These are the tests that matter most in Request O, because a wrong EMI is the
one output of this system a customer might act on directly. The expected
figures below are the standard published values for their inputs, worked from
the closed-form formula — not recorded from this implementation's own output,
which would only prove it is consistent with itself.

Everything is `Decimal`. A test that asserted against a float would be
asserting the bug it was meant to catch.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.assistant.calculators.emi import (
    EMI_MAX_TENURE_MONTHS,
    CalculationError,
    calculate_emi,
)
from app.services.assistant.calculators.fd import (
    CompoundingFrequency,
    calculate_fd_maturity,
)

D = Decimal


class TestEmi:
    def test_a_standard_loan_matches_the_published_figure(self) -> None:
        """10,00,000 at 9% over 120 months is quoted everywhere as 12,667.58."""
        result = calculate_emi(D("1000000"), D("9"), 120)

        assert result.monthly_emi == D("12667.58")
        assert result.total_payment == D("1520109.60")
        assert result.total_interest == D("520109.60")

    def test_a_second_independent_case(self) -> None:
        """5,00,000 at 10.5% over 60 months.

        The closed form gives 10746.9502..., so the paisa figure is 10746.95.
        Cross-checked against an independent float evaluation of
        `P*r*(1+r)^n / ((1+r)^n - 1)` rather than against this module.
        """
        result = calculate_emi(D("500000"), D("10.5"), 60)

        assert result.monthly_emi == D("10746.95")

    def test_a_zero_rate_is_principal_divided_by_tenure(self) -> None:
        """The closed form is undefined at zero, so this path is separate."""
        result = calculate_emi(D("120000"), D("0"), 12)

        assert result.monthly_emi == D("10000.00")
        assert result.total_interest == D("0.00")

    def test_a_one_month_tenure_repays_principal_plus_one_month_of_interest(self) -> None:
        result = calculate_emi(D("100000"), D("12"), 1)

        # One month at 12%/year = 1% -> 101,000.
        assert result.monthly_emi == D("101000.00")

    def test_results_are_exact_decimals_not_floats(self) -> None:
        result = calculate_emi(D("1000000"), D("9"), 120)

        assert isinstance(result.monthly_emi, Decimal)
        assert result.monthly_emi.as_tuple().exponent == -2

    def test_totals_are_derived_from_the_rounded_instalment(self) -> None:
        """What the customer pays is the rounded figure, twelve times over."""
        result = calculate_emi(D("1000000"), D("9"), 120)

        assert result.total_payment == result.monthly_emi * 120

    def test_the_rate_used_is_declared_as_not_an_au_bank_rate(self) -> None:
        result = calculate_emi(D("100000"), D("9"), 12)

        assert any("NOT" in note and "AU Bank" in note for note in result.assumptions)

    def test_assumptions_name_the_fees_that_are_excluded(self) -> None:
        result = calculate_emi(D("100000"), D("9"), 12)

        assert any("processing fees" in note for note in result.assumptions)

    @pytest.mark.parametrize(
        ("principal", "rate", "tenure"),
        [
            (D("0"), D("9"), 12),
            (D("-1"), D("9"), 12),
            (D("100000"), D("-0.01"), 12),
            (D("100000"), D("101"), 12),
            (D("100000"), D("9"), 0),
            (D("100000"), D("9"), -1),
            (D("100000"), D("9"), EMI_MAX_TENURE_MONTHS + 1),
            (D("10000000000"), D("9"), 12),
        ],
    )
    def test_invalid_inputs_are_refused(
        self, principal: Decimal, rate: Decimal, tenure: int
    ) -> None:
        with pytest.raises(CalculationError):
            calculate_emi(principal, rate, tenure)

    def test_a_non_integer_tenure_is_refused(self) -> None:
        """Half a month is not a repayment schedule."""
        with pytest.raises(CalculationError):
            calculate_emi(D("100000"), D("9"), 12.5)  # type: ignore[arg-type]

    def test_a_boolean_tenure_is_refused(self) -> None:
        """`True` is an `int` in Python; a one-month loan must be asked for."""
        with pytest.raises(CalculationError):
            calculate_emi(D("100000"), D("9"), True)  # type: ignore[arg-type]

    def test_a_non_finite_input_is_refused(self) -> None:
        with pytest.raises(CalculationError):
            calculate_emi(D("NaN"), D("9"), 12)


class TestFixedDeposit:
    def test_quarterly_compounding_over_one_year(self) -> None:
        """1,00,000 at 7% for 12 months, quarterly: 1,07,185.90."""
        result = calculate_fd_maturity(D("100000"), D("7"), 12, CompoundingFrequency.QUARTERLY)

        assert result.maturity_amount == D("107185.90")
        assert result.interest_earned == D("7185.90")

    def test_simple_interest_does_not_compound(self) -> None:
        result = calculate_fd_maturity(D("100000"), D("7"), 12, CompoundingFrequency.SIMPLE)

        assert result.maturity_amount == D("107000.00")

    def test_annual_compounding_over_two_years(self) -> None:
        """1,00,000 at 10% for 24 months annually: 1,21,000."""
        result = calculate_fd_maturity(D("100000"), D("10"), 24, CompoundingFrequency.ANNUALLY)

        assert result.maturity_amount == D("121000.00")

    def test_monthly_compounding_exceeds_quarterly(self) -> None:
        """More frequent compounding must pay more, all else equal."""
        monthly = calculate_fd_maturity(D("100000"), D("7"), 12, CompoundingFrequency.MONTHLY)
        quarterly = calculate_fd_maturity(D("100000"), D("7"), 12, CompoundingFrequency.QUARTERLY)

        assert monthly.maturity_amount > quarterly.maturity_amount

    def test_frequencies_are_strictly_ordered(self) -> None:
        amounts = [
            calculate_fd_maturity(D("100000"), D("8"), 36, frequency).maturity_amount
            for frequency in (
                CompoundingFrequency.SIMPLE,
                CompoundingFrequency.ANNUALLY,
                CompoundingFrequency.HALF_YEARLY,
                CompoundingFrequency.QUARTERLY,
                CompoundingFrequency.MONTHLY,
            )
        ]

        assert amounts == sorted(amounts)

    def test_a_partial_period_is_declared_not_hidden(self) -> None:
        """7 months quarterly is two whole quarters plus a remainder."""
        result = calculate_fd_maturity(D("100000"), D("7"), 7, CompoundingFrequency.QUARTERLY)

        assert any("partial" in note for note in result.assumptions)
        assert any("simple interest" in note for note in result.assumptions)

    def test_a_whole_number_of_periods_says_so(self) -> None:
        result = calculate_fd_maturity(D("100000"), D("7"), 12, CompoundingFrequency.QUARTERLY)

        assert any("exactly 4 complete" in note for note in result.assumptions)

    def test_tax_is_explicitly_not_deducted(self) -> None:
        result = calculate_fd_maturity(D("100000"), D("7"), 12, CompoundingFrequency.QUARTERLY)

        assert any("TDS" in note for note in result.assumptions)

    def test_the_rate_is_declared_as_not_an_au_bank_rate(self) -> None:
        result = calculate_fd_maturity(D("100000"), D("7"), 12, CompoundingFrequency.QUARTERLY)

        assert any("NOT" in note and "AU Bank" in note for note in result.assumptions)

    @pytest.mark.parametrize(
        ("principal", "rate", "tenure"),
        [
            (D("0"), D("7"), 12),
            (D("100000"), D("-1"), 12),
            (D("100000"), D("7"), 0),
            (D("100000"), D("7"), 1000),
        ],
    )
    def test_invalid_inputs_are_refused(
        self, principal: Decimal, rate: Decimal, tenure: int
    ) -> None:
        with pytest.raises(CalculationError):
            calculate_fd_maturity(principal, rate, tenure)

    def test_an_unknown_compounding_value_is_refused(self) -> None:
        with pytest.raises(CalculationError):
            calculate_fd_maturity(D("100000"), D("7"), 12, "weekly")  # type: ignore[arg-type]

    def test_a_zero_rate_returns_the_principal(self) -> None:
        result = calculate_fd_maturity(D("100000"), D("0"), 12, CompoundingFrequency.QUARTERLY)

        assert result.maturity_amount == D("100000.00")
        assert result.interest_earned == D("0.00")
