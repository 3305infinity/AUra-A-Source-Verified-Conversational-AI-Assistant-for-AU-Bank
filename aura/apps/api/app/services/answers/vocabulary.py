"""Shared retail-banking vocabulary for reasoning about what a number means.

A figure in a banking document is never free-floating. `199` means nothing;
"the annual fee on a classic debit card is 199 for an urban-branch customer,
waived in the first year" means something, and the difference is four pieces of
binding: **subject** (which charge), **variant** (which product tier),
**segment** (which customer or branch category), and **condition** (what has to
be true).

This module holds that vocabulary and the functions that read it off a piece of
text. It exists as its own module because two separate checks need exactly the
same lists, and they must not drift apart:

* `conflicts.py` uses it to decide whether two different values *contradict*
  each other or merely describe different things. A rural minimum balance of
  2,000 and an urban one of 5,000 are both true.
* `entailment.py` uses it to decide whether a claim is bound the same way its
  cited evidence is. A claim that moves 199 from the debit card to the savings
  account has preserved the number and broken the meaning.

The lists were originally private to `conflicts.py`. They were moved here when
the second consumer appeared, rather than imported across a module boundary by
their private names, because a second copy of banking vocabulary is a second
thing to keep correct.

These are patterns, not understanding. The limitation is stated in
`entailment.py` where it matters most.
"""

from __future__ import annotations

from app.services.assistant.topics import phrase_position

__all__ = [
    "CONDITION_TERMS",
    "SEGMENT_TERMS",
    "SUBJECT_TERMS",
    "VARIANT_TERMS",
    "conditions_of",
    "qualifiers_of",
    "segments_of",
    "subject_of",
    "variants_of",
]


#: Words that identify what a number is *about*. A claim mentioning "annual
#: fee" and one mentioning "replacement charge" are not in conflict even at
#: different amounts, because they describe different charges.
SUBJECT_TERMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("annual fee", ("annual fee", "annual maintenance", "yearly fee", "वार्षिक शुल्क")),
    ("replacement charge", ("replacement", "reissue", "re-issue", "प्रतिस्थापन")),
    ("joining fee", ("joining fee", "issuance fee", "issue fee")),
    ("late payment fee", ("late payment", "late fee", "overdue")),
    ("interest rate", ("interest", "rate of interest", "ब्याज", "प्रतिफल")),
    ("minimum balance", ("minimum balance", "average balance", "न्यूनतम शेष")),
    ("penalty", ("penalty", "penal", "shortfall", "जुर्माना", "दंड")),
    ("premature withdrawal", ("premature", "before maturity", "early closure")),
    ("atm withdrawal", ("atm", "cash withdrawal", "नकद निकासी", "एटीएम")),
    ("tenure", ("tenure", "term", "maturity", "अवधि")),
    ("eligibility age", ("age", "aged", "years of age", "आयु")),
)

#: Qualifiers that make two different values compatible. A difference that any
#: of these could explain is not reported as a contradiction.
VARIANT_TERMS: tuple[str, ...] = (
    "classic",
    "platinum",
    "gold",
    "silver",
    "premium",
    "signature",
    "infinite",
    "titanium",
    "basic",
    "lite",
    "select",
    "priority",
)

SEGMENT_TERMS: tuple[str, ...] = (
    "senior",
    "sixty",
    "60 years",
    "student",
    "salary",
    "salaried",
    "staff",
    "employee",
    "women",
    "minor",
    "nri",
    "pensioner",
    # The counterpart category. A rate "for the general public" is explicitly
    # *not* the senior-citizen rate, and without this term that restriction is
    # invisible — a claim moving the general rate onto senior citizens would
    # read as unqualified and pass.
    "general public",
    # Branch category. This is *the* axis Indian retail banking uses for
    # minimum balance — the same account carries one figure at a metro branch
    # and another at a rural one, and every schedule of charges is written
    # that way. Its absence made the commonest legitimate pattern in the
    # domain read as a contradiction: two chunks stating 5,000 for an urban
    # branch and 2,000 for a rural one were reported as conflicting sources,
    # so the answer refused instead of giving both figures.
    "rural",
    "urban",
    "semi-urban",
    "semi urban",
    "metro",
    "metropolitan",
    "ग्रामीण",
    "शहरी",
    "महानगर",
    "वरिष्ठ",
    "छात्र",
)

CONDITION_TERMS: tuple[str, ...] = (
    "first year",
    "waived",
    "waiver",
    "if ",
    "unless",
    "provided that",
    "subject to",
    "except",
    # Distinct from "except" — no substring relationship, and "exempt" is how
    # a fee schedule usually writes a waiver for a customer category.
    "exempt",
    "exemption",
    "only for",
    "in case",
    "after the",
    "beyond",
    "up to",
    "above",
    "below",
    "minimum of",
    "maximum of",
    "छूट",
    "शर्त",
)


def _contains(haystack_lower: str, term: str) -> bool:
    """Whether `term` occurs in `haystack_lower` as a word, not as a substring.

    Delegates to `phrase_position`, the same matcher the topic and
    multilingual layers use, so one rule governs every piece of banking
    vocabulary in the system.

    This is not fussiness. Naive `in` matching had `"age"` — the eligibility-age
    term — matching inside **aver**``age``, so every sentence stating an
    *average* balance was labelled as being about *age*. `conflicts.py`
    therefore compared minimum-balance figures under the wrong subject, which
    both suppressed real contradictions and invented false ones. The same trap
    is waiting in "term" (inside *determine*), "nil" (*nominal*) and "select"
    (*selected*).
    """
    return phrase_position(haystack_lower, term) >= 0


def subject_of(text: str) -> str | None:
    """Infer what a number in `text` describes, from the vocabulary around it.

    First match wins, so `SUBJECT_TERMS` is ordered specific-before-general:
    "annual fee" is tested before "interest", because a sentence can contain
    both and the more specific label is the useful one.
    """
    lowered = text.lower()
    for label, terms in SUBJECT_TERMS:
        if any(_contains(lowered, term) for term in terms):
            return label
    return None


def variants_of(text: str) -> frozenset[str]:
    """Product tiers named in `text` (classic, platinum, …)."""
    lowered = text.lower()
    return frozenset(term for term in VARIANT_TERMS if _contains(lowered, term))


def segments_of(text: str) -> frozenset[str]:
    """Customer or branch categories named in `text` (senior, rural, …)."""
    lowered = text.lower()
    return frozenset(term for term in SEGMENT_TERMS if _contains(lowered, term))


def conditions_of(text: str) -> frozenset[str]:
    """Conditional markers in `text` (waived, subject to, if …)."""
    lowered = text.lower()
    return frozenset(term.strip() for term in CONDITION_TERMS if _contains(lowered, term.strip()))


def qualifiers_of(text: str) -> frozenset[str]:
    """Every term that could legitimately explain a different value.

    Namespaced (`variant:`, `segment:`, `condition:`) so a caller can tell why
    two statements were separated, and so the three vocabularies cannot
    collide on a shared word.
    """
    found: set[str] = set()
    found.update(f"variant:{term}" for term in variants_of(text))
    found.update(f"segment:{term}" for term in segments_of(text))
    found.update(f"condition:{term}" for term in conditions_of(text))
    return frozenset(found)
