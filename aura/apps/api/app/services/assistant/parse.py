"""Pulling calculator inputs out of a question, conservatively.

"EMI for 5 lakh at 9% over 5 years" contains three numbers that mean three
different things, and a calculator that guesses wrong quotes a confident,
precise, wrong instalment. So this module is deliberately timid:

* **Units are required to claim a number.** A percentage needs a `%` or the
  word "percent"; a tenure needs "year"/"month". Only after those are removed
  is a remaining number eligible to be the principal.
* **Ambiguity yields nothing.** Two candidate principals, or none, returns
  `None` for that field rather than picking one. The workflow then asks the
  user, which is the correct behaviour — a missing input is a question, never
  an assumption.
* **Nothing is defaulted.** There is no fallback rate, tenure or compounding
  frequency. AUra does not know AU Bank's rates and must not supply one.

Whatever is parsed is reported back in `inferred_fields`, so a caller can show
"we read this as ₹5,00,000" and a user can correct a misparse before acting on
the number.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from app.services.answers.facts import normalise_digits
from app.services.assistant.calculators.fd import CompoundingFrequency
from app.services.assistant.state import CalculationInputs

__all__ = ["parse_calculation_inputs"]

_NUM = r"\d+(?:,\d+)*(?:\.\d+)?"

#: Indian scale words. Written as multipliers rather than expanded inline so
#: "1.5 lakh" works as naturally as "150000".
_SCALES: tuple[tuple[str, Decimal], ...] = (
    ("crore", Decimal(10_000_000)),
    ("cr", Decimal(10_000_000)),
    ("lakh", Decimal(100_000)),
    ("lac", Decimal(100_000)),
    ("lakhs", Decimal(100_000)),
    ("thousand", Decimal(1_000)),
    ("k", Decimal(1_000)),
)

_RATE = re.compile(
    rf"({_NUM})\s*(?:%|percent|per\s*cent|p\.?a\.?|pct)",
    re.IGNORECASE,
)
_TENURE_YEARS = re.compile(rf"({_NUM})\s*(?:years?|yrs?|saal|varsh)\b", re.IGNORECASE)
_TENURE_MONTHS = re.compile(rf"({_NUM})\s*(?:months?|mths?|mahine|maah)\b", re.IGNORECASE)
_SCALED = re.compile(
    rf"({_NUM})\s*(crore|cr|lakhs|lakh|lac|thousand|k)\b",
    re.IGNORECASE,
)
_BARE = re.compile(rf"(?<![\d.]){_NUM}(?![\d.])")

_COMPOUNDING = (
    (CompoundingFrequency.MONTHLY, re.compile(r"\bmonthly\s+compound|compounded\s+monthly", re.I)),
    (
        CompoundingFrequency.QUARTERLY,
        re.compile(r"\bquarterly\s+compound|compounded\s+quarterly|\bquarterly\b", re.I),
    ),
    (
        CompoundingFrequency.HALF_YEARLY,
        re.compile(r"half[-\s]?yearly|semi[-\s]?annual", re.I),
    ),
    (
        CompoundingFrequency.ANNUALLY,
        re.compile(r"\bannually\s+compound|compounded\s+annually|\byearly\s+compound", re.I),
    ),
    (CompoundingFrequency.SIMPLE, re.compile(r"simple\s+interest", re.I)),
)


def _to_decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


def _mask(text: str, span: tuple[int, int]) -> str:
    """Blank out a consumed span so a later, looser pattern cannot reuse it."""
    start, end = span
    return text[:start] + " " * (end - start) + text[end:]


def parse_calculation_inputs(question: str) -> CalculationInputs:
    """Best-effort extraction. Returns `None` for anything not clearly stated."""
    text = normalise_digits(question)
    inferred: list[str] = []

    rate: Decimal | None = None
    tenure_months: int | None = None
    principal: Decimal | None = None
    compounding: CompoundingFrequency | None = None

    # 1. Rate first: it is the only field with an unambiguous marker.
    match = _RATE.search(text)
    if match:
        rate = _to_decimal(match.group(1))
        if rate is not None:
            inferred.append("annual_rate_percent")
            text = _mask(text, match.span())

    # 2. Tenure. Months beat years when both appear, because "18 months" in a
    #    sentence that also says "1.5 years" is the more precise statement.
    month_match = _TENURE_MONTHS.search(text)
    year_match = _TENURE_YEARS.search(text)
    if month_match:
        value = _to_decimal(month_match.group(1))
        if value is not None and value == value.to_integral_value():
            tenure_months = int(value)
            inferred.append("tenure_months")
            text = _mask(text, month_match.span())
    elif year_match:
        value = _to_decimal(year_match.group(1))
        if value is not None:
            months = value * 12
            if months == months.to_integral_value():
                tenure_months = int(months)
                inferred.append("tenure_months")
                text = _mask(text, year_match.span())

    # 3. Principal. A scaled figure ("5 lakh") is unambiguous; fall back to a
    #    bare number only when exactly one remains.
    scaled = _SCALED.search(text)
    if scaled:
        base = _to_decimal(scaled.group(1))
        if base is not None:
            multiplier = dict(_SCALES)[scaled.group(2).lower()]
            principal = base * multiplier
            inferred.append("principal")
            text = _mask(text, scaled.span())
    else:
        bare = _BARE.findall(text)
        if len(bare) == 1:
            principal = _to_decimal(bare[0])
            if principal is not None:
                inferred.append("principal")

    for frequency, pattern in _COMPOUNDING:
        if pattern.search(question):
            compounding = frequency
            inferred.append("compounding")
            break

    return CalculationInputs(
        principal=principal,
        annual_rate_percent=rate,
        tenure_months=tenure_months,
        compounding=compounding,
        inferred_fields=tuple(inferred),
    )
