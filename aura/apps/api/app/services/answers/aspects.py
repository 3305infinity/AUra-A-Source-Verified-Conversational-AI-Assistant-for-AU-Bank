"""Breaking a multi-part question into the things it actually asks.

"What is the annual fee, who is eligible, and when is it waived?" is three
questions. Answering the first two and staying silent about the third is not a
complete answer — it is a partial one, and the difference has to be visible to
the caller or a reader will assume the silence means "nothing to say".

So a question is decomposed into **aspects**, each matched by vocabulary, and
after generation every requested aspect is either covered by a claim or listed
as unestablished. That is what turns `PARTIAL` from a vague label into a
specific statement of what is missing.

The vocabulary is keyword-based and therefore imperfect: it will miss an
aspect phrased unusually, and the result is an answer reported as complete
when it addressed only part of the question. That failure mode is recorded as
a limitation rather than hidden, and it is the reason `unanswered_aspects`
is additive — an aspect is only ever *added* to the outstanding list by this
module, never used to suppress a claim.
"""

from __future__ import annotations

from dataclasses import dataclass

# `base` does not import this module, so this is a leaf-to-leaf import and not
# a cycle: base -> facts, presentation, retrieval.evidence only.
from app.services.answers.base import Language

__all__ = ["ASPECTS", "Aspect", "aspects_in", "covered_aspects"]


@dataclass(frozen=True, slots=True)
class Aspect:
    key: str
    #: Shown to a user in "could not be established" text, so it reads as
    #: part of a sentence rather than as an identifier.
    label: str
    terms: tuple[str, ...]
    #: The same label in Devanagari Hindi and in romanised Hindi.
    #:
    #: These exist because the sentence that names an unestablished aspect is
    #: shown to the person who asked, and it was being shown in English
    #: whatever they asked in -- "दस्तावेज़ों ने the eligibility criteria
    #: स्थापित नहीं किया". Every other user-facing string in this package is
    #: translated through `messages.py`; these labels were the one set that
    #: got interpolated into a translated sentence while staying English, so
    #: translating the sentence alone could not fix it.
    #:
    #: Defaulted to the English label so an aspect added without translations
    #: degrades to today's behaviour rather than to a KeyError. The
    #: completeness of this table is asserted in the tests.
    label_hi: str = ""
    label_hi_latn: str = ""

    def label_for(self, language: Language) -> str:
        """The label in the language the answer is being written in."""
        if language is Language.HINDI and self.label_hi:
            return self.label_hi
        if language is Language.HINGLISH and self.label_hi_latn:
            return self.label_hi_latn
        return self.label


ASPECTS: tuple[Aspect, ...] = (
    Aspect(
        "fee",
        "the fee or charge",
        ("fee", "charge", "cost", "price", "shulk", "शुल्क", "चार्ज"),
        "शुल्क या प्रभार",
        "fee ya charge",
    ),
    Aspect(
        "waiver",
        "the waiver conditions",
        ("waiv", "waived", "exempt", "free of charge", "no charge", "छूट", "माफ"),
        "छूट की शर्तें",
        "waiver ki sharten",
    ),
    Aspect(
        "eligibility",
        "the eligibility criteria",
        (
            "eligib",
            "qualify",
            "qualifies",
            "who can",
            "criteria",
            "requirement",
            "पात्रता",
            "योग्यता",
        ),
        "पात्रता की शर्तें",
        "eligibility criteria",
    ),
    Aspect(
        "rate",
        "the interest rate",
        ("interest", "rate", "return", "yield", "ब्याज", "दर"),
        "ब्याज दर",
        "interest rate",
    ),
    Aspect(
        "tenure",
        "the tenure or term",
        ("tenure", "term", "duration", "maturity", "period", "अवधि", "समय"),
        "अवधि या कार्यकाल",
        "tenure ya avadhi",
    ),
    Aspect(
        "limit",
        "the applicable limit",
        ("limit", "maximum", "minimum", "cap", "सीमा", "अधिकतम", "न्यूनतम"),
        "लागू सीमा",
        "applicable limit",
    ),
    Aspect(
        "penalty",
        "the penalty or charges for default",
        ("penalty", "penal", "fine", "default", "shortfall", "जुर्माना", "दंड"),
        "जुर्माना या चूक पर प्रभार",
        "penalty ya default par charges",
    ),
    Aspect(
        "process",
        "the process or steps involved",
        ("how do i", "how to", "process", "procedure", "steps", "apply", "प्रक्रिया", "कैसे"),
        "प्रक्रिया या आवश्यक चरण",
        "process ya zaroori steps",
    ),
    Aspect(
        "timing",
        "the applicable dates or timings",
        ("when", "date", "timing", "hours", "effective", "कब", "तारीख", "समय"),
        "लागू तिथियाँ या समय",
        "applicable dates ya timings",
    ),
    Aspect(
        "document",
        "the documents required",
        ("document", "proof", "kyc", "papers", "दस्तावेज"),
        "आवश्यक दस्तावेज़",
        "zaroori documents",
    ),
)


def aspects_in(question: str) -> tuple[Aspect, ...]:
    """Which aspects a question asks about.

    A question matching nothing returns empty, which the caller treats as "one
    undifferentiated question" rather than as "asks about nothing".
    """
    if not question:
        return ()
    lowered = question.lower()
    return tuple(aspect for aspect in ASPECTS if any(term in lowered for term in aspect.terms))


def covered_aspects(texts: list[str]) -> frozenset[str]:
    """Which aspects the generated claims actually speak to."""
    joined = " ".join(texts).lower()
    return frozenset(
        aspect.key for aspect in ASPECTS if any(term in joined for term in aspect.terms)
    )
