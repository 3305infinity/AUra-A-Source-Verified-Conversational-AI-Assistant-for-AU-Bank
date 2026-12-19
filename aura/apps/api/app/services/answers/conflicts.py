"""Detecting genuine contradictions between approved sources.

The hard part of this module is not finding differing numbers. It is **not
reporting** the ones that are supposed to differ. A corpus of banking
documents is full of numbers that disagree perfectly legitimately:

* a savings account fee and a card fee
* the same fee for a Classic and a Platinum variant
* a rate for the general public and one for senior citizens
* last year's schedule and this year's

Flagging those as contradictions would make the conflict report worthless
within one real corpus — a reader who sees ten false alarms stops reading the
eleventh, which is the real one. So the default is **silence**, and a conflict
is reported only when two statements survive every separating test:

1. Same fact kind (money against money, rate against rate).
2. Same subject, inferred from the product and fee vocabulary around the
   number, not merely from the document they live in.
3. Different value.
4. No qualifier that explains the difference — variant, customer segment,
   condition, or a different effective period.

Rule 4 is where most honest differences are excluded. Where a difference *is*
explained by effective dates, that is reported as `date_separated` rather than
resolved: this system does not assume the newest document wins. Which version
applies is a policy question about the source, and picking the later date
would silently answer it. A superseded document should have been filtered out
by retrieval's version check; if two *active* versions disagree, that is a
corpus problem a human needs to see.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

from app.services.answers.base import Claim, ConflictReport
from app.services.answers.facts import Fact, FactKind
from app.services.answers.vocabulary import qualifiers_of, subject_of
from app.services.assistant.topics import products_in_text

__all__ = ["detect_conflicts"]


#: Kinds worth comparing. A bare COUNT is too ambiguous to contradict safely —
#: "5 free withdrawals" and "3 free withdrawals" may well be different
#: account types with nothing in the text to separate them.
_COMPARABLE: frozenset[FactKind] = frozenset(
    {FactKind.MONEY, FactKind.PERCENT, FactKind.DURATION, FactKind.AGE}
)

_KIND_LABEL = {
    FactKind.MONEY: "fee or charge",
    FactKind.PERCENT: "rate",
    FactKind.DURATION: "tenure or period",
    FactKind.AGE: "eligibility age",
}


@dataclass(frozen=True, slots=True)
class _Statement:
    claim: Claim
    fact: Fact
    subject: str
    qualifiers: frozenset[str]
    #: Banking products named in the claim's own text. Empty where the claim
    #: names none, which is treated as "could be about anything" rather than
    #: as a product of its own.
    products: frozenset[str]


def _statements(claims: tuple[Claim, ...]) -> list[_Statement]:
    out: list[_Statement] = []
    for claim in claims:
        subject = subject_of(claim.text)
        if subject is None:
            continue
        qualifiers = qualifiers_of(claim.text)
        products = frozenset(products_in_text(claim.text))
        for fact in claim.facts:
            if fact.kind in _COMPARABLE:
                out.append(_Statement(claim, fact, subject, qualifiers, products))
    return out


def _effective_dates(statement: _Statement) -> set[object]:
    return {c.effective_date for c in statement.claim.citations if c.effective_date is not None}


def _same_product(left: _Statement, right: _Statement) -> bool:
    """Whether two statements plausibly describe the same product.

    Two separating tests, at two levels of granularity.

    **Different products.** "The annual fee on the savings account is 250
    rupees" and "the annual fee on the current account is 750 rupees" share a
    subject — an annual fee — and differ only in the product they are about.
    Without this test a straightforward product comparison came back as
    CONFLICTING_EVIDENCE, which is both wrong and useless: comparing two
    products is a thing users ask for constantly, and the answer cannot be
    "these sources disagree".

    **Different variants of one product.** Classic against Platinum. Checked
    separately because the two live in different vocabularies: a variant is a
    qualifier on a product, not a product.

    A claim that names *no* product does not separate from anything. Silence
    about the product is not evidence that it is a different one, and treating
    it as such would suppress the real contradictions this module exists to
    find — which almost always appear in terse fee-schedule lines.
    """
    if left.products and right.products and not (left.products & right.products):
        return False

    left_variants = {q for q in left.qualifiers if q.startswith("variant:")}
    right_variants = {q for q in right.qualifiers if q.startswith("variant:")}
    named_different_variants = (
        bool(left_variants) and bool(right_variants) and left_variants != right_variants
    )
    return not named_different_variants


def _separating_qualifiers(left: _Statement, right: _Statement) -> set[str]:
    """Qualifiers present on one side only, which could explain a difference."""
    return set(left.qualifiers) ^ set(right.qualifiers)


def detect_conflicts(claims: tuple[Claim, ...]) -> tuple[ConflictReport, ...]:
    """Report pairs of claims that genuinely appear to contradict each other.

    Returns an empty tuple for the overwhelmingly common case where differing
    numbers are differing because they describe different things.
    """
    statements = _statements(claims)
    reports: list[ConflictReport] = []
    seen: set[tuple[str, str, str]] = set()

    for left, right in itertools.combinations(statements, 2):
        if left.fact.kind is not right.fact.kind:
            continue
        if left.subject != right.subject:
            continue
        if left.fact.same_as(right.fact):
            continue
        if left.claim.text == right.claim.text:
            continue
        if not _same_product(left, right):
            continue

        separating = _separating_qualifiers(left, right)
        if separating:
            # A segment, variant or condition on one side and not the other
            # explains the difference. Not a contradiction.
            continue

        left_dates = _effective_dates(left)
        right_dates = _effective_dates(right)
        date_separated = bool(left_dates and right_dates and left_dates != right_dates)

        key = (left.subject, left.fact.raw, right.fact.raw)
        if key in seen:
            continue
        seen.add(key)

        if date_separated:
            explanation = (
                f"Two approved sources state different values for {left.subject} "
                f"({left.fact.raw} and {right.fact.raw}) and carry different "
                "effective dates. Which one applies depends on the date in "
                "question; this system does not assume the later document "
                "supersedes the earlier one."
            )
        else:
            explanation = (
                f"Two approved sources state different values for {left.subject}: "
                f"{left.fact.raw} and {right.fact.raw}. No product variant, "
                "customer segment, condition or effective date in the retrieved "
                "text explains the difference."
            )

        reports.append(
            ConflictReport(
                subject=left.subject,
                kind=_KIND_LABEL.get(left.fact.kind, left.fact.kind.value),
                explanation=explanation,
                claims=(left.claim, right.claim),
                date_separated=date_separated,
            )
        )

    return tuple(reports)
