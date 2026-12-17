"""Typed numeric and date facts extracted from text.

This module is the foundation of both grounding verification and conflict
detection, and it exists because the dangerous failures in a banking assistant
are numeric. "The fee is 199 rupees" and "The fee is 299 rupees" differ by one
character and by the entire answer. Comparing raw strings would miss that
`Rs 1,999`, `₹1999` and `1999 rupees` are the same amount, while treating
`12 months` and `12%` as comparable.

So every number is extracted with a **kind** and a **normalised value**:

* `MONEY` — Rs / ₹ / INR / rupees, commas stripped
* `PERCENT` — %, per cent, percent
* `DURATION` — days, months, years, normalised to days
* `AGE` — years of age
* `COUNT` — bare counts ("5 free transactions")
* `DATE` — ISO, `d Month yyyy`, and `dd/mm/yyyy`

Two rules matter more than the patterns:

**Devanagari digits are normalised to ASCII.** `१९९` is 199. Without this a
Hindi passage's numbers would be invisible to grounding, and a Hindi answer
could state any figure at all without the check noticing.

**`dd/mm/yyyy` is read day-first.** Indian convention. `01/04/2026` is 1 April,
not 4 January. Reading it the American way would silently shift every effective
date by months, and effective dates decide which policy applies.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from datetime import date

__all__ = [
    "Fact",
    "FactKind",
    "extract_facts",
    "normalise_digits",
]


class FactKind(str, enum.Enum):
    MONEY = "money"
    PERCENT = "percent"
    DURATION = "duration"
    AGE = "age"
    COUNT = "count"
    DATE = "date"


@dataclass(frozen=True, slots=True)
class Fact:
    """One numeric or date assertion found in text."""

    kind: FactKind
    #: Normalised for comparison: rupees, percent, days, years, or a count.
    #: `None` for a date, which carries `date_value` instead.
    value: float | None
    date_value: date | None = None
    #: The text as it appeared, for display in a conflict report.
    raw: str = ""

    def same_as(self, other: Fact) -> bool:
        """Whether two facts assert the same thing."""
        if self.kind is not other.kind:
            return False
        if self.kind is FactKind.DATE:
            return self.date_value == other.date_value
        if self.value is None or other.value is None:
            return False
        # Absolute tolerance, not relative: 0.01 separates 7.25% from 7.26%,
        # and both are real distinct rates.
        return abs(self.value - other.value) < 0.005


# --------------------------------------------------------------------------- #
# Digit normalisation
# --------------------------------------------------------------------------- #

#: Devanagari digits, mapped to their ASCII equivalents.
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def normalise_digits(text: str) -> str:
    """Map Devanagari digits to ASCII, leaving everything else untouched."""
    return text.translate(_DEVANAGARI_DIGITS)


# --------------------------------------------------------------------------- #
# Patterns
# --------------------------------------------------------------------------- #

_NUM = r"\d[\d,]*(?:\.\d+)?"

# Currency either side of the number: "Rs 199", "199 rupees", "₹1,999.00".
# `रुपये` and `रु` included so a Hindi passage's amounts are found too.
_MONEY_RE = re.compile(
    rf"(?:(?:\b(?:rs|inr)\b\.?|₹)\s*({_NUM}))"
    rf"|(?:({_NUM})\s*(?:\b(?:rupees|rupee)\b|रुपये|रुपए|\bरु\.?))",
    re.IGNORECASE,
)

_PERCENT_RE = re.compile(
    rf"({_NUM})\s*(?:%|\bper\s*cent\b|\bpercent\b|प्रतिशत|फीसदी)",
    re.IGNORECASE,
)

_DURATION_RE = re.compile(
    rf"({_NUM})\s*(\bdays?\b|\bmonths?\b|\byears?\b|दिन|माह|महीने|महीना|साल|वर्ष)",
    re.IGNORECASE,
)

# "sixty years of age", "aged 60 and above", "60 वर्ष की आयु"
_AGE_RE = re.compile(
    rf"(?:\baged?\s+({_NUM}))"
    rf"|(?:({_NUM})\s*(?:years?|वर्ष|साल)\s*(?:of\s+age|or\s+above|and\s+above|की\s+आयु))",
    re.IGNORECASE,
)

_COUNT_RE = re.compile(
    rf"({_NUM})\s*(?:free\s+)?"
    r"(?:transactions?|withdrawals?|times?|cheques?|attempts?|"
    r"लेनदेन|निकासी|बार)",
    re.IGNORECASE,
)

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_SLASH_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_LONG_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+"
    r"(january|february|march|april|may|june|july|august|september|october|november|december)"
    r"\s+(\d{4})\b",
    re.IGNORECASE,
)

_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

_DURATION_DAYS = {
    "day": 1.0,
    "days": 1.0,
    "दिन": 1.0,
    "month": 30.0,
    "months": 30.0,
    "माह": 30.0,
    "महीने": 30.0,
    "महीना": 30.0,
    "year": 365.0,
    "years": 365.0,
    "साल": 365.0,
    "वर्ष": 365.0,
}


def _to_float(raw: str) -> float | None:
    try:
        return float(raw.replace(",", ""))
    except ValueError:  # pragma: no cover - the pattern already constrains this
        return None


def _add(facts: list[Fact], kind: FactKind, value: float | None, raw: str) -> None:
    if value is not None:
        facts.append(Fact(kind=kind, value=value, raw=raw.strip()))


def extract_facts(text: str) -> tuple[Fact, ...]:
    """Extract every numeric and date fact from `text`.

    Order of extraction matters. Percent, money, age and duration are matched
    before bare counts, so "5 free transactions" is a COUNT while the 7.5 in
    "7.5% interest" is never also counted as one. A number claimed by a more
    specific pattern is masked out before the next pattern runs.
    """
    if not text:
        return ()

    working = normalise_digits(text)
    facts: list[Fact] = []

    def consume(pattern: re.Pattern[str], handler) -> None:  # type: ignore[no-untyped-def]
        nonlocal working
        spans: list[tuple[int, int]] = []
        for match in pattern.finditer(working):
            handler(match)
            spans.append(match.span())
        # Blank out what was matched so a later, broader pattern cannot claim
        # the same digits a second time under a different kind.
        for start, end in reversed(spans):
            working = working[:start] + " " * (end - start) + working[end:]

    consume(
        _PERCENT_RE,
        lambda m: _add(facts, FactKind.PERCENT, _to_float(m.group(1)), m.group(0)),
    )
    consume(
        _MONEY_RE,
        lambda m: _add(facts, FactKind.MONEY, _to_float(m.group(1) or m.group(2)), m.group(0)),
    )
    consume(
        _AGE_RE,
        lambda m: _add(facts, FactKind.AGE, _to_float(m.group(1) or m.group(2)), m.group(0)),
    )

    def _duration(match: re.Match[str]) -> None:
        amount = _to_float(match.group(1))
        if amount is None:
            return
        unit = match.group(2).lower()
        facts.append(
            Fact(
                kind=FactKind.DURATION,
                value=amount * _DURATION_DAYS.get(unit, 1.0),
                raw=match.group(0).strip(),
            )
        )

    consume(_DURATION_RE, _duration)
    consume(
        _COUNT_RE,
        lambda m: _add(facts, FactKind.COUNT, _to_float(m.group(1)), m.group(0)),
    )

    facts.extend(_extract_dates(text))
    return tuple(facts)


def _extract_dates(text: str) -> list[Fact]:
    """Dates are read from the original text, not the masked copy.

    A date's digits are never claimed by the numeric patterns above — none of
    them match `2026-04-01` — so there is nothing to mask, and reading the
    original avoids any ordering dependence.
    """
    found: list[Fact] = []

    def keep(year: int, month: int, day: int, raw: str) -> None:
        try:
            found.append(
                Fact(kind=FactKind.DATE, value=None, date_value=date(year, month, day), raw=raw)
            )
        except ValueError:
            # 31 February and similar. Not a date, so not a fact — silently
            # ignored rather than guessed at.
            return

    for match in _ISO_DATE_RE.finditer(text):
        keep(int(match.group(1)), int(match.group(2)), int(match.group(3)), match.group(0))

    for match in _SLASH_DATE_RE.finditer(text):
        # Day first. Indian convention; see the module docstring.
        keep(int(match.group(3)), int(match.group(2)), int(match.group(1)), match.group(0))

    for match in _LONG_DATE_RE.finditer(text):
        keep(
            int(match.group(3)),
            _MONTHS[match.group(2).lower()],
            int(match.group(1)),
            match.group(0),
        )

    return found
