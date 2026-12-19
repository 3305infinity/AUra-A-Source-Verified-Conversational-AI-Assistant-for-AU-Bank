"""Fixed-deposit maturity, computed exactly.

Same rule as the EMI calculator: arithmetic is deterministic Python, never a
language model, and the interest rate is always supplied by the caller. AUra
does not know AU Bank's FD rates, does not default one, and does not read one
out of a retrieved document to feed it in here — a quoted maturity amount
carries far more apparent authority than a sentence, and it must not be built
on a number nobody verified.

**On partial compounding periods.** A 7-month deposit compounded quarterly
completes two quarters with one month left over. Indian banks conventionally
compound the completed periods and apply simple interest across the remainder,
so that is what this does — and it says so in `assumptions` rather than
silently choosing. The alternative, raising the growth factor to a fractional
power, is defensible mathematics and the wrong answer for a term deposit.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

from app.services.assistant.calculators.emi import CalculationError

__all__ = [
    "FD_MAX_PRINCIPAL",
    "FD_MAX_RATE_PERCENT",
    "FD_MAX_TENURE_MONTHS",
    "CompoundingFrequency",
    "FdResult",
    "calculate_fd_maturity",
]


class CompoundingFrequency(str, enum.Enum):
    """How often interest is added to the principal.

    `SIMPLE` is not a compounding frequency at all; it is included because
    short-tenure deposits are frequently quoted on simple interest, and making
    the caller express that explicitly is better than having them pass
    `ANNUALLY` for a six-month deposit and get a different number than their
    passbook shows.
    """

    SIMPLE = "simple"
    ANNUALLY = "annually"
    HALF_YEARLY = "half_yearly"
    QUARTERLY = "quarterly"
    MONTHLY = "monthly"

    @property
    def periods_per_year(self) -> int:
        """Compounding events per year. Zero means no compounding at all."""
        return {
            CompoundingFrequency.SIMPLE: 0,
            CompoundingFrequency.ANNUALLY: 1,
            CompoundingFrequency.HALF_YEARLY: 2,
            CompoundingFrequency.QUARTERLY: 4,
            CompoundingFrequency.MONTHLY: 12,
        }[self]


FD_MAX_PRINCIPAL = Decimal("1000000000")  # 100 crore
FD_MAX_RATE_PERCENT = Decimal("100")
FD_MAX_TENURE_MONTHS = 240  # 20 years

_PAISE = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class FdResult:
    principal: Decimal
    annual_rate_percent: Decimal
    tenure_months: int
    compounding: CompoundingFrequency
    maturity_amount: Decimal
    interest_earned: Decimal
    assumptions: tuple[str, ...]


def _quantise(value: Decimal) -> Decimal:
    return value.quantize(_PAISE, rounding=ROUND_HALF_UP)


def calculate_fd_maturity(
    principal: Decimal,
    annual_rate_percent: Decimal,
    tenure_months: int,
    compounding: CompoundingFrequency = CompoundingFrequency.QUARTERLY,
) -> FdResult:
    """Compute the maturity value of a term deposit."""
    if not isinstance(tenure_months, int) or isinstance(tenure_months, bool):
        raise CalculationError("Tenure must be a whole number of months.")
    if not isinstance(compounding, CompoundingFrequency):
        raise CalculationError("Unknown compounding frequency.")

    try:
        principal = Decimal(principal)
        annual_rate_percent = Decimal(annual_rate_percent)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise CalculationError("Principal and rate must be decimal numbers.") from exc

    if not principal.is_finite() or not annual_rate_percent.is_finite():
        raise CalculationError("Principal and rate must be finite numbers.")
    if principal <= 0:
        raise CalculationError("Principal must be greater than zero.")
    if principal > FD_MAX_PRINCIPAL:
        raise CalculationError(f"Principal must not exceed {FD_MAX_PRINCIPAL:f}.")
    if annual_rate_percent < 0:
        raise CalculationError("Interest rate must not be negative.")
    if annual_rate_percent > FD_MAX_RATE_PERCENT:
        raise CalculationError(f"Interest rate must not exceed {FD_MAX_RATE_PERCENT:f}%.")
    if tenure_months < 1:
        raise CalculationError("Tenure must be at least one month.")
    if tenure_months > FD_MAX_TENURE_MONTHS:
        raise CalculationError(f"Tenure must not exceed {FD_MAX_TENURE_MONTHS} months.")

    assumptions = [
        "A fixed rate held for the whole tenure, with no premature withdrawal.",
        "Interest is reinvested, not paid out periodically; a payout deposit "
        "returns less at maturity.",
        "Gross of tax. TDS and any applicable surcharge are NOT deducted here.",
        "The interest rate used is the one supplied in the request. It is NOT "
        "an AU Bank rate and was not read from any AU Bank document.",
    ]

    with localcontext() as ctx:
        ctx.prec = 50
        rate = annual_rate_percent / Decimal(100)
        years = Decimal(tenure_months) / Decimal(12)

        if compounding is CompoundingFrequency.SIMPLE:
            maturity = principal * (Decimal(1) + rate * years)
            assumptions.append("Simple interest: interest is not added to the principal.")
        else:
            per_year = Decimal(compounding.periods_per_year)
            periodic_rate = rate / per_year
            exact_periods = Decimal(tenure_months) * per_year / Decimal(12)
            whole_periods = int(exact_periods)  # truncates toward zero
            leftover = exact_periods - Decimal(whole_periods)

            maturity = principal * (Decimal(1) + periodic_rate) ** whole_periods
            if leftover > 0:
                # Simple interest across the incomplete final period.
                maturity = maturity * (Decimal(1) + periodic_rate * leftover)
                assumptions.append(
                    f"The tenure covers {whole_periods} complete "
                    f"{compounding.value.replace('_', '-')} period(s) plus a partial "
                    "one. Completed periods are compounded and the remainder is "
                    "credited as simple interest, which is the common Indian "
                    "convention; a bank applying a different convention will "
                    "quote a slightly different figure."
                )
            else:
                assumptions.append(
                    f"The tenure is exactly {whole_periods} complete "
                    f"{compounding.value.replace('_', '-')} compounding period(s)."
                )

        maturity_amount = _quantise(maturity)

    return FdResult(
        principal=_quantise(principal),
        annual_rate_percent=annual_rate_percent,
        tenure_months=tenure_months,
        compounding=compounding,
        maturity_amount=maturity_amount,
        interest_earned=_quantise(maturity_amount - _quantise(principal)),
        assumptions=tuple(assumptions),
    )
