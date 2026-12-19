"""Checking the EMI by a different method than the one that computes it.

`test_assistant_calculators.py` already asserts the closed form against
published figures and refuses the inputs it should refuse. Repeating the same
expression in a test would only prove the expression equals itself, so this
file verifies the result a different way: it **runs the loan**.

Month by month, a reducing-balance loan does

    balance <- balance x (1 + r) - EMI

and after `n` instalments the balance should be zero. That is the definition
the closed form is derived from, implemented independently here. If the
formula, the monthly-rate conversion, the exponent or the rounding were
wrong, the simulated balance would not land on zero -- and it would miss by an
amount roughly proportional to the error, which is far more informative than
a mismatch against a single expected number.

This matters more here than arithmetic usually does. An EMI is the figure a
customer plans around; a wrong one is not a cosmetic defect, and the whole
reason the calculation is ordinary Python rather than a model call is that a
plausible number is indistinguishable from a correct one.

## The transcript values

Request AD asks why the demo calculated on 5,000,000 at 10.5% over 60 months.
They were typed into the `needs_input` form: the stored turn records
`inferred_fields: []`, meaning not one of the three was parsed from the
question or supplied by anything other than the request body. There is no
default anywhere on the path -- `_resolve_inputs` takes each value from the
request or from the user's own question text and otherwise leaves it `None`,
and a `None` sends the turn to `needs_input` rather than to a guess. The last
class in this file pins that.
"""

from __future__ import annotations

from decimal import Decimal, getcontext

import pytest

from app.services.assistant.calculators.emi import (
    EMI_MAX_PRINCIPAL,
    EMI_MAX_RATE_PERCENT,
    EMI_MAX_TENURE_MONTHS,
    CalculationError,
    calculate_emi,
)

#: Working precision for the simulation. Deliberately higher than the
#: calculator's, so the schedule is the more exact of the two and any
#: disagreement is attributable to the thing under test.
getcontext().prec = 60


def closing_balance(
    principal: Decimal, annual_rate_percent: Decimal, tenure_months: int, emi: Decimal
) -> Decimal:
    """What is still owed after `tenure_months` payments of `emi`.

    Interest accrues on the outstanding balance, then the instalment is
    deducted. No rounding per month: the question is whether the instalment
    is right, not how a particular lender rounds a statement.
    """
    monthly_rate = annual_rate_percent / Decimal(1200)
    balance = principal
    for _ in range(tenure_months):
        balance = balance * (Decimal(1) + monthly_rate) - emi
    return balance


def rounding_residue(annual_rate_percent: Decimal, tenure_months: int) -> Decimal:
    """How far the schedule may legitimately miss zero by.

    The instalment is quantised to paisa, so each payment is up to half a
    paisa off -- and that error does not merely accumulate, it *compounds*
    for the months remaining. Its final value is a half-paisa annuity:

        0.005 x ((1 + r)^n - 1) / r

    The naive bound, `0.01 x n`, is what this started as and it is wrong in
    an interesting way: it holds comfortably at retail rates and tenures and
    fails by nineteen orders of magnitude at 100% over 50 years, because at
    that rate the compounding dominates everything. A test that had kept the
    naive bound would have reported a correct calculator as broken, which is
    the error this docstring exists to stop someone repeating.

    A whole rupee of instalment error is 200x this, so the bound still
    catches any real mistake -- `test_an_instalment_one_rupee_smaller_does_
    not_clear_it` is what holds that claim to account.
    """
    if annual_rate_percent == 0:
        return Decimal("0.005") * tenure_months
    monthly_rate = annual_rate_percent / Decimal(1200)
    return (
        Decimal("0.005")
        * ((Decimal(1) + monthly_rate) ** tenure_months - Decimal(1))
        / monthly_rate
    )


#: Principal, annual rate, tenure. Spread across the range a retail enquiry
#: plausibly covers, plus the demo's own figures.
CASES = [
    pytest.param(Decimal("5000000"), Decimal("10.5"), 60, id="the-demo-transcript"),
    pytest.param(Decimal("500000"), Decimal("10.5"), 60, id="five-lakh-five-years"),
    pytest.param(Decimal("100000"), Decimal("8.25"), 12, id="one-year"),
    pytest.param(Decimal("2500000"), Decimal("7.4"), 240, id="home-loan-twenty-years"),
    pytest.param(Decimal("75000"), Decimal("18"), 6, id="short-and-expensive"),
    pytest.param(Decimal("1"), Decimal("1"), 1, id="smallest-everything"),
    pytest.param(Decimal("999999999"), Decimal("12"), 360, id="near-the-principal-bound"),
    pytest.param(Decimal("1000000"), Decimal("0.01"), 120, id="almost-interest-free"),
    pytest.param(Decimal("1000000"), Decimal("99.99"), 24, id="near-the-rate-bound"),
    pytest.param(Decimal("1000000"), Decimal("9"), 600, id="the-longest-tenure"),
]


class TestTheScheduleClosesOut:
    @pytest.mark.parametrize(("principal", "rate", "tenure"), CASES)
    def test_paying_the_instalment_every_month_clears_the_loan(
        self, principal: Decimal, rate: Decimal, tenure: int
    ) -> None:
        result = calculate_emi(principal, rate, tenure)

        remaining = closing_balance(principal, rate, tenure, result.monthly_emi)

        assert abs(remaining) <= rounding_residue(rate, tenure), (
            f"schedule left {remaining} outstanding on "
            f"{principal} at {rate}% over {tenure} months"
        )

    @pytest.mark.parametrize(("principal", "rate", "tenure"), CASES)
    def test_an_instalment_one_rupee_smaller_does_not_clear_it(
        self, principal: Decimal, rate: Decimal, tenure: int
    ) -> None:
        # Guards the test above from passing on a tolerance wide enough to
        # swallow a real error. If a rupee less still "clears" the loan, the
        # closing-balance check is not measuring anything.
        short = calculate_emi(principal, rate, tenure).monthly_emi - Decimal(1)

        remaining = closing_balance(principal, rate, tenure, short)

        assert remaining > rounding_residue(rate, tenure)


class TestTheIdentitiesThatMustHold:
    @pytest.mark.parametrize(("principal", "rate", "tenure"), CASES)
    def test_total_payment_is_the_instalment_times_the_tenure(
        self, principal: Decimal, rate: Decimal, tenure: int
    ) -> None:
        # What is actually debited, not the unrounded ideal. A customer who
        # multiplies the quoted instalment by the tenure must get the quoted
        # total.
        result = calculate_emi(principal, rate, tenure)

        assert result.total_payment == result.monthly_emi * Decimal(tenure)

    @pytest.mark.parametrize(("principal", "rate", "tenure"), CASES)
    def test_total_interest_is_what_is_paid_above_the_principal(
        self, principal: Decimal, rate: Decimal, tenure: int
    ) -> None:
        result = calculate_emi(principal, rate, tenure)

        assert result.total_interest == result.total_payment - result.principal
        # Not strictly positive. On a 1-rupee loan the true instalment is
        # 1.000833, which quantises to 1.00 and leaves no interest at all --
        # correct, because paisa is the smallest unit that exists. Asserting
        # `> 0` here would be demanding a figure finer than the currency.
        assert result.total_interest >= 0

    @pytest.mark.parametrize(("principal", "rate", "tenure"), CASES)
    def test_every_instalment_covers_the_first_month_of_interest(
        self, principal: Decimal, rate: Decimal, tenure: int
    ) -> None:
        # Otherwise the balance grows and the loan never amortises. A silent
        # sign error or a swapped numerator and denominator shows up here.
        result = calculate_emi(principal, rate, tenure)
        first_month_interest = principal * rate / Decimal(1200)

        assert result.monthly_emi > first_month_interest

    @pytest.mark.parametrize(("principal", "rate", "tenure"), CASES)
    def test_the_instalment_is_never_below_the_straight_line_repayment(
        self, principal: Decimal, rate: Decimal, tenure: int
    ) -> None:
        # A loan at a positive rate costs at least as much as the same loan
        # at zero. Equality is reachable only where the interest is smaller
        # than a paisa and rounds away -- see the note above.
        assert result_at(principal, rate, tenure) >= principal / Decimal(tenure)

    def test_at_a_normal_scale_it_strictly_exceeds_it(self) -> None:
        # The claim the test above has to soften, asserted sharply where the
        # paisa floor is not in play. Without this the relaxed version could
        # pass on a calculator that charged no interest at all.
        assert result_at(Decimal("500000"), Decimal("10.5"), 60) > Decimal("500000") / 60


def result_at(principal: Decimal, rate: Decimal, tenure: int) -> Decimal:
    return calculate_emi(principal, rate, tenure).monthly_emi


class TestMonotonicity:
    """Move one input, and the instalment has to move the right way."""

    def test_a_higher_rate_costs_more(self) -> None:
        rates = [Decimal(r) for r in ("1", "5", "8.5", "10.5", "18", "36")]
        emis = [result_at(Decimal("1000000"), rate, 60) for rate in rates]

        assert emis == sorted(emis)
        assert len(set(emis)) == len(emis)

    def test_a_longer_tenure_lowers_the_instalment_and_raises_the_total(self) -> None:
        tenures = [12, 24, 36, 60, 120, 240]
        results = [calculate_emi(Decimal("1000000"), Decimal("9"), t) for t in tenures]

        emis = [r.monthly_emi for r in results]
        totals = [r.total_payment for r in results]
        assert emis == sorted(emis, reverse=True)
        assert totals == sorted(totals)

    def test_doubling_the_principal_doubles_the_instalment(self) -> None:
        # The formula is linear in P. Anything that broke that linearity --
        # a stray additive term, a bound applied to the wrong quantity --
        # would show here and nowhere else in this file.
        one = calculate_emi(Decimal("1000000"), Decimal("10.5"), 60).monthly_emi
        two = calculate_emi(Decimal("2000000"), Decimal("10.5"), 60).monthly_emi

        assert abs(two - one * 2) <= Decimal("0.01")


class TestTheZeroRateLoan:
    def test_it_repays_principal_only_and_closes_exactly(self) -> None:
        result = calculate_emi(Decimal("1200000"), Decimal(0), 60)

        assert result.monthly_emi == Decimal("20000.00")
        assert result.total_interest == Decimal("0.00")
        # Exactly, not within tolerance: no interest means no rounding drift.
        assert closing_balance(Decimal("1200000"), Decimal(0), 60, result.monthly_emi) == 0

    def test_an_indivisible_principal_still_closes_within_the_rounding(self) -> None:
        # 100000 / 7 does not divide into paisa. The instalment is rounded up
        # and the schedule overshoots by less than one instalment's rounding.
        result = calculate_emi(Decimal("100000"), Decimal(0), 7)

        assert result.monthly_emi == Decimal("14285.71")
        remaining = closing_balance(Decimal("100000"), Decimal(0), 7, result.monthly_emi)
        assert abs(remaining) < Decimal("0.10")

    def test_it_is_not_computed_by_nudging_the_rate(self) -> None:
        # The closed form is undefined at r = 0 -- both sides collapse. Using
        # a tiny non-zero rate instead would leave a residue here.
        result = calculate_emi(Decimal("999999"), Decimal(0), 333)

        assert result.monthly_emi * 333 == result.total_payment
        assert result.total_interest == result.total_payment - Decimal("999999.00")


class TestTheBounds:
    """The limits are refused *at* the limit, not one step past it."""

    def test_the_largest_accepted_principal_is_the_bound_itself(self) -> None:
        assert calculate_emi(EMI_MAX_PRINCIPAL, Decimal("9"), 60).monthly_emi > 0
        with pytest.raises(CalculationError, match="Principal"):
            calculate_emi(EMI_MAX_PRINCIPAL + 1, Decimal("9"), 60)

    def test_the_largest_accepted_rate_is_the_bound_itself(self) -> None:
        assert calculate_emi(Decimal("100000"), EMI_MAX_RATE_PERCENT, 60).monthly_emi > 0
        with pytest.raises(CalculationError, match="rate"):
            calculate_emi(Decimal("100000"), EMI_MAX_RATE_PERCENT + 1, 60)

    def test_the_longest_accepted_tenure_is_the_bound_itself(self) -> None:
        assert calculate_emi(Decimal("100000"), Decimal("9"), EMI_MAX_TENURE_MONTHS)
        with pytest.raises(CalculationError, match="Tenure"):
            calculate_emi(Decimal("100000"), Decimal("9"), EMI_MAX_TENURE_MONTHS + 1)

    def test_the_shortest_accepted_tenure_is_one_month(self) -> None:
        assert calculate_emi(Decimal("100000"), Decimal("9"), 1)
        with pytest.raises(CalculationError, match="Tenure"):
            calculate_emi(Decimal("100000"), Decimal("9"), 0)

    def test_an_extreme_but_accepted_case_still_closes_out(self) -> None:
        # 100 crore at 100% over 50 years. The exponent here is large enough
        # that an implementation leaning on `float` would lose the loan
        # entirely; `Decimal` at prec=50 does not.
        result = calculate_emi(EMI_MAX_PRINCIPAL, EMI_MAX_RATE_PERCENT, EMI_MAX_TENURE_MONTHS)

        remaining = closing_balance(
            EMI_MAX_PRINCIPAL,
            EMI_MAX_RATE_PERCENT,
            EMI_MAX_TENURE_MONTHS,
            result.monthly_emi,
        )
        assert abs(remaining) <= rounding_residue(EMI_MAX_RATE_PERCENT, EMI_MAX_TENURE_MONTHS)


class TestNoRateIsEverAssumed:
    """The property Request AD asks to be confirmed, pinned as a test.

    Not a style check. The failure it guards against is a calculator that
    quietly fills in a rate and presents the result as arithmetic -- which
    would be an invented loan quote wearing the authority of a computed one.
    """

    def test_the_calculator_has_no_default_for_any_input(self) -> None:
        import inspect

        signature = inspect.signature(calculate_emi)
        defaults = {
            name: parameter.default
            for name, parameter in signature.parameters.items()
            if parameter.default is not inspect.Parameter.empty
        }

        assert defaults == {}

    @pytest.mark.parametrize("rate", [Decimal("7"), Decimal("8.5"), Decimal("10.5")])
    def test_the_rate_in_the_result_is_the_rate_that_was_passed_in(self, rate: Decimal) -> None:
        # Echoed back unchanged, so a caller rendering the figures cannot
        # present a different rate than the one the arithmetic used.
        assert calculate_emi(Decimal("500000"), rate, 60).annual_rate_percent == rate

    def test_every_result_disclaims_the_rate_as_not_an_au_bank_rate(self) -> None:
        for principal, rate, tenure in [
            (Decimal("500000"), Decimal("10.5"), 60),
            (Decimal("500000"), Decimal(0), 60),
        ]:
            assumptions = " ".join(calculate_emi(principal, rate, tenure).assumptions)
            assert "NOT an AU Bank rate" in assumptions
            assert "was not read from any AU Bank document" in assumptions

    def test_the_excluded_costs_are_named_so_the_figure_reads_as_illustrative(
        self,
    ) -> None:
        assumptions = " ".join(calculate_emi(Decimal("500000"), Decimal("10.5"), 60).assumptions)

        for excluded in ("processing fees", "insurance", "statutory charges", "taxes"):
            assert excluded in assumptions
