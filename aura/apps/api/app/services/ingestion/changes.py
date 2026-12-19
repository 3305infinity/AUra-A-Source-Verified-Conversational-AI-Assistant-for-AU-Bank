"""Deciding what kind of change a re-crawl found.

The phase brief is explicit that not every textual change is financially
important, and that matters more here than it looks. A bank's product page
carries a "last updated" stamp, a rotating marketing strip and sometimes a
session token; if every byte difference were reported as a rate change, the
change log would be noise and an operator would stop reading it — which is
worse than having no change log at all.

So the rule is: a change is `EDITORIAL` unless there is *evidence* for
something stronger, and the evidence is recorded alongside the verdict. The
categoriser extracts the things that actually matter — percentages, rupee
amounts, effective dates, eligibility wording, table rows — compares those
sets, and reports only the differences it can point at.

This module is deliberately pure: text in, verdicts out, no database and no
network. That is what makes it testable against real before/after pairs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.db.models import ChangeCategory

__all__ = ["ChangeVerdict", "categorise_change"]


#: A percentage: "7.25%", "7.25 % p.a.". The capture keeps the number so two
#: pages differing only in spacing do not read as a rate change.
_RATE = re.compile(r"(\d{1,3}(?:\.\d{1,4})?)\s*%")

#: A rupee amount: "Rs. 250", "₹1,500", "INR 10,000". Written to tolerate the
#: three spellings AU Bank's pages actually mix.
#: The `\b` goes *inside* the abbreviation rather than after the optional dot:
#: `\bRs\.?\b` cannot match "Rs. 250", because there is no word boundary
#: between the full stop and the following space, so the dot is given back and
#: `\s*` is then asked to match it. That silently found no amounts at all on
#: every page written "Rs. 250" — which is most of them.
_AMOUNT = re.compile(
    r"(?:₹|\bRs\b\.?|\bINR\b)\s*([0-9][0-9,]*(?:\.\d{1,2})?)",
    re.IGNORECASE,
)

#: An effective date: "w.e.f. 01.04.2026", "with effect from 1 April 2026",
#: "effective 2026-04-01".
_EFFECTIVE_DATE = re.compile(
    r"(?:w\.?e\.?f\.?|with effect from|effective(?:\s+from)?)\s*[:\-]?\s*"
    r"([0-9]{1,4}[-/.\s][A-Za-z0-9]{1,9}[-/.\s][0-9]{2,4})",
    re.IGNORECASE,
)

#: Wording that carries eligibility meaning. A change inside a sentence
#: containing one of these is treated as an eligibility change.
_ELIGIBILITY_TERMS = (
    "eligibility",
    "eligible",
    "minimum balance",
    "minimum age",
    "maximum age",
    "age limit",
    "documents required",
    "kyc",
    "income proof",
    "credit score",
    "cibil",
    "resident",
    "nri",
)

#: Wording that marks a line as being about charges rather than rates.
_FEE_TERMS = (
    "fee",
    "charge",
    "penalty",
    "commission",
    "amc",
    "annual maintenance",
)


@dataclass(frozen=True, slots=True)
class ChangeVerdict:
    """What changed between two versions of a page."""

    #: Every category that applies, most significant first. Never empty: an
    #: unchanged pair is not passed here, and anything else is at least
    #: EDITORIAL.
    categories: tuple[ChangeCategory, ...]
    #: Whether anything financially meaningful moved. Drives whether the change
    #: is surfaced to an operator as needing review.
    material: bool
    #: Evidence for the verdict. Numbers and dates only — never page text, so
    #: a change record cannot become a copy of the source.
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def primary(self) -> ChangeCategory:
        return self.categories[0]


def _rates(text: str) -> set[str]:
    # Normalised so "7.5" and "7.50" are the same rate; a trailing zero is
    # formatting, not a rate change.
    return {_normalise_number(match) for match in _RATE.findall(text)}


def _amounts(text: str) -> set[str]:
    return {_normalise_number(match.replace(",", "")) for match in _AMOUNT.findall(text)}


def _effective_dates(text: str) -> set[str]:
    return {" ".join(match.split()).lower() for match in _EFFECTIVE_DATE.findall(text)}


def _normalise_number(raw: str) -> str:
    """`7.50` and `7.5` are the same number; `7.05` is not `7.5`."""
    try:
        value = float(raw)
    except ValueError:
        return raw
    # Format without trailing zeros, keeping up to four decimals.
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def _table_rows(text: str) -> set[str]:
    """Rendered table rows.

    `extract_html` emits a table row as cells joined by `" | "`, so a line
    containing that separator is a row. Whitespace is collapsed because
    re-rendered HTML changes spacing constantly without changing the data.
    """
    rows: set[str] = set()
    for line in text.splitlines():
        if " | " in line:
            rows.add(" ".join(line.split()).lower())
    return rows


def _lines_mentioning(text: str, terms: tuple[str, ...]) -> set[str]:
    """Normalised lines that mention any of `terms`."""
    found: set[str] = set()
    for line in text.splitlines():
        collapsed = " ".join(line.split()).lower()
        if collapsed and any(term in collapsed for term in terms):
            found.add(collapsed)
    return found


def _summarise(previous: set[str], current: set[str]) -> dict[str, Any]:
    """Added/removed, bounded so a rewritten page cannot produce a huge row."""
    added = sorted(current - previous)
    removed = sorted(previous - current)
    return {
        "added": added[:20],
        "removed": removed[:20],
        "added_count": len(added),
        "removed_count": len(removed),
    }


def categorise_change(previous_text: str, new_text: str) -> ChangeVerdict:
    """Classify the difference between two versions of the same page.

    The caller has already established that the content hashes differ; this
    decides what that difference *was*.
    """
    categories: list[ChangeCategory] = []
    details: dict[str, Any] = {}

    previous_rates, new_rates = _rates(previous_text), _rates(new_text)
    if previous_rates != new_rates:
        categories.append(ChangeCategory.RATE_CHANGED)
        details["rates"] = _summarise(previous_rates, new_rates)

    previous_amounts, new_amounts = _amounts(previous_text), _amounts(new_text)
    if previous_amounts != new_amounts:
        # An amount that moved on a line about fees is a fee change. Without
        # that qualifier every loan page would look like a fee change whenever
        # an example loan amount was edited.
        previous_fee_lines = _lines_mentioning(previous_text, _FEE_TERMS)
        new_fee_lines = _lines_mentioning(new_text, _FEE_TERMS)
        if previous_fee_lines != new_fee_lines:
            categories.append(ChangeCategory.FEE_CHANGED)
            details["fees"] = _summarise(previous_amounts, new_amounts)

    previous_dates, new_dates = _effective_dates(previous_text), _effective_dates(new_text)
    if previous_dates != new_dates:
        categories.append(ChangeCategory.EFFECTIVE_DATE_CHANGED)
        details["effective_dates"] = _summarise(previous_dates, new_dates)

    previous_eligibility = _lines_mentioning(previous_text, _ELIGIBILITY_TERMS)
    new_eligibility = _lines_mentioning(new_text, _ELIGIBILITY_TERMS)
    if previous_eligibility != new_eligibility:
        categories.append(ChangeCategory.ELIGIBILITY_CHANGED)
        # Line counts only. The lines themselves are page text and do not
        # belong in a change record.
        details["eligibility"] = {
            "added_count": len(new_eligibility - previous_eligibility),
            "removed_count": len(previous_eligibility - new_eligibility),
        }

    previous_rows, new_rows = _table_rows(previous_text), _table_rows(new_text)
    if previous_rows != new_rows:
        categories.append(ChangeCategory.TABLE_CHANGED)
        details["tables"] = {
            "added_count": len(new_rows - previous_rows),
            "removed_count": len(previous_rows - new_rows),
            "previous_row_count": len(previous_rows),
            "new_row_count": len(new_rows),
        }

    if not categories:
        # Something differed — the hashes said so — but nothing this module can
        # point at moved. Saying "editorial" is the honest answer; inventing a
        # category would be worse than admitting the change is unclassified.
        return ChangeVerdict(
            categories=(ChangeCategory.EDITORIAL,),
            material=False,
            details={
                "note": "Text differs, but no rate, amount, date, table or eligibility "
                "wording changed."
            },
        )

    material = any(
        category
        in (
            ChangeCategory.RATE_CHANGED,
            ChangeCategory.FEE_CHANGED,
            ChangeCategory.ELIGIBILITY_CHANGED,
            ChangeCategory.EFFECTIVE_DATE_CHANGED,
        )
        for category in categories
    )
    return ChangeVerdict(categories=tuple(categories), material=material, details=details)
