"""Equated monthly instalment, computed exactly.

Arithmetic is the one part of a banking assistant that must never involve a
language model. An LLM asked for an EMI produces a plausible number, and a
plausible number is indistinguishable from a correct one until someone signs a
loan agreement against it. So this module is ordinary Python with `Decimal`,
and the orchestration layer calls it rather than describing it to a model.

`Decimal` rather than `float` because money in base-2 floating point does not
round the way a repayment schedule does: `0.1 + 0.2 != 0.3` is a curiosity in
most software and a reconciliation failure here.

**What this does NOT do.** It does not know AU Bank's interest rates. The rate
is a required input supplied by the caller, never looked up, never defaulted,
never inferred from retrieved documents. A calculator that guessed a rate would
be presenting an invented quote as arithmetic.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

__all__ = [
    "EMI_MAX_PRINCIPAL",
    "EMI_MAX_RATE_PERCENT",
    "EMI_MAX_TENURE_MONTHS",
    "CalculationError",
    "EmiResult",
    "calculate_emi",
]


class CalculationError(ValueError):
    """An input the calculator refuses.

    A `ValueError` subclass so a caller that forgets to catch it still fails
    loudly rather than proceeding with a wrong number.
    """


#: Bounds exist so a request cannot ask for an exponentiation that takes
#: unbounded time or produces a meaningless answer. They are generous enough
#: that no genuine retail enquiry hits them, and they are *limits*, not
#: product rules — AUra does not know AU Bank's actual lending limits and does
#: not imply them here.
EMI_MAX_PRINCIPAL = Decimal("1000000000")  # 100 crore
EMI_MAX_RATE_PERCENT = Decimal("100")
EMI_MAX_TENURE_MONTHS = 600  # 50 years

_PAISE = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class EmiResult:
    """One repayment schedule summary.

    Every field is exact to the paisa. `assumptions` travels with the numbers
    so a caller cannot render the figures without the caveats that make them
    meaningful.
    """

    principal: Decimal
    annual_rate_percent: Decimal
    tenure_months: int
    monthly_emi: Decimal
    total_payment: Decimal
    total_interest: Decimal
    assumptions: tuple[str, ...]


def _quantise(value: Decimal) -> Decimal:
    """Round to paisa, half-up.

    Half-up rather than Python's default banker's rounding because that is what
    Indian lenders quote and what a customer checking the figure by hand will
    get. The choice is stated rather than inherited.
    """
    return value.quantize(_PAISE, rounding=ROUND_HALF_UP)


def calculate_emi(
    principal: Decimal,
    annual_rate_percent: Decimal,
    tenure_months: int,
) -> EmiResult:
    """Compute the EMI for a reducing-balance loan.

        EMI = P x r x (1 + r)^n / ((1 + r)^n - 1)

    where `r` is the monthly rate and `n` the number of instalments. At a zero
    rate the formula is undefined (both sides collapse to zero), so that case
    is handled separately as simple division rather than by nudging the rate to
    a small non-zero value.
    """
    if not isinstance(tenure_months, int) or isinstance(tenure_months, bool):
        raise CalculationError("Tenure must be a whole number of months.")

    try:
        principal = Decimal(principal)
        annual_rate_percent = Decimal(annual_rate_percent)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise CalculationError("Principal and rate must be decimal numbers.") from exc

    if not principal.is_finite() or not annual_rate_percent.is_finite():
        raise CalculationError("Principal and rate must be finite numbers.")
    if principal <= 0:
        raise CalculationError("Principal must be greater than zero.")
    if principal > EMI_MAX_PRINCIPAL:
        raise CalculationError(f"Principal must not exceed {EMI_MAX_PRINCIPAL:f}.")
    if annual_rate_percent < 0:
        raise CalculationError("Interest rate must not be negative.")
    if annual_rate_percent > EMI_MAX_RATE_PERCENT:
        raise CalculationError(f"Interest rate must not exceed {EMI_MAX_RATE_PERCENT:f}%.")
    if tenure_months < 1:
        raise CalculationError("Tenure must be at least one month.")
    if tenure_months > EMI_MAX_TENURE_MONTHS:
        raise CalculationError(f"Tenure must not exceed {EMI_MAX_TENURE_MONTHS} months.")

    assumptions = [
        "Reducing-balance interest, compounded monthly.",
        "A fixed interest rate for the whole tenure; a floating rate would change the instalment.",
        "Equal instalments, each paid on schedule, with no prepayment or default.",
        "Excludes processing fees, insurance, statutory charges and taxes.",
        "The interest rate used is the one supplied in the request. It is NOT "
        "an AU Bank rate and was not read from any AU Bank document.",
    ]

    # Extra working precision so the intermediate power does not lose paisa,
    # then one explicit rounding at the end. Local, so no global state changes.
    with localcontext() as ctx:
        ctx.prec = 50

        if annual_rate_percent == 0:
            raw_emi = principal / Decimal(tenure_months)
            assumptions.append("A zero interest rate repays principal only.")
        else:
            monthly_rate = annual_rate_percent / Decimal(1200)
            growth = (Decimal(1) + monthly_rate) ** tenure_months
            raw_emi = principal * monthly_rate * growth / (growth - Decimal(1))

        monthly_emi = _quantise(raw_emi)

    # Totals are derived from the *rounded* instalment, because that is the
    # amount actually debited each month. Deriving them from the unrounded
    # figure would produce a total the customer never pays.
    total_payment = _quantise(monthly_emi * Decimal(tenure_months))
    total_interest = _quantise(total_payment - principal)
    assumptions.append(
        "Total payment is the rounded monthly instalment multiplied by the "
        "tenure, which is what is actually debited; lenders commonly adjust "
        "the final instalment by a few paisa."
    )

    return EmiResult(
        principal=_quantise(principal),
        annual_rate_percent=annual_rate_percent,
        tenure_months=tenure_months,
        monthly_emi=monthly_emi,
        total_payment=total_payment,
        total_interest=total_interest,
        assumptions=tuple(assumptions),
    )
