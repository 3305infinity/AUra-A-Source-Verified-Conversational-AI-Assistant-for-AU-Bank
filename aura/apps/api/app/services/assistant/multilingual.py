"""Making a Hindi or Hinglish question retrievable against an English corpus.

The problem is concrete and was measured before it was solved. Asked
"Mujhe FD ke interest rates batao", the system detected Hinglish correctly,
routed correctly, and then retrieved nothing useful — because the corpus says
*fixed deposit* and *interest rate*, and keyword search over an English text
index has never heard of *FD* or *byaj dar*. Dense retrieval with a
multilingual embedding model helps, but keyword search is half of the hybrid
and it was contributing nothing at all for these questions.

## The approach, and what it deliberately is not

It is **not** translation. Nothing here rewrites the user's sentence into
English, and nothing is sent to a translation service. A blind
translate-then-retrieve step would throw away the original phrasing, make the
answer's language a guess about a guess, and put an unreviewable model between
the user and the evidence.

What happens instead is **term augmentation**. The original question is kept
byte-for-byte, and canonical English banking terms are *appended* for the
Hindi and Hinglish terms that were recognised:

    original  : "Mujhe FD ke interest rates batao."
    normalised: "Mujhe FD ke interest rates batao. fixed deposit"
    mappings  : FD → fixed deposit

Three properties follow from appending rather than substituting:

* **The user's words survive.** Dense retrieval still sees the real question,
  which is what a multilingual embedding model is good at; keyword retrieval
  additionally sees terms the English index actually contains.
* **It cannot corrupt the question.** A substitution that picks the wrong
  sense changes what was asked. An append can only add a term that is either
  useful or inert.
* **It is auditable.** `NormalisedQuery.mappings` names every substitution
  that was made, which script it came from, and what it mapped to. An operator
  can read why a Hindi question retrieved a particular English document
  without rerunning anything.

## What this does not do

It does not translate the *answer*. Evidence comes back in whatever language
the document was written in, and rendering it in the user's language is the
provider's job — constrained by `facts_preserved`, which refuses any rendering
that changes a number. See `docs/multilingual.md`.

It is a fixed lexicon, not a model. A term nobody listed is invisible, which
shows up as weaker retrieval rather than as a wrong answer. Every entry maps
to a term that appears in ordinary Indian banking English, so an appended term
is always something a real document might contain.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.answers.base import Language
from app.services.assistant.topics import PRODUCT_LABELS, phrase_position

__all__ = [
    "BANKING_LEXICON",
    "NormalisedQuery",
    "TermMapping",
    "normalise_query",
]


@dataclass(frozen=True, slots=True)
class TermMapping:
    """One recognised term and the English it contributed."""

    #: Exactly as it appeared in the question.
    source: str
    #: The canonical English term appended for it.
    english: str
    #: "devanagari" or "latin" — which script the source was written in.
    script: str


@dataclass(frozen=True, slots=True)
class NormalisedQuery:
    #: The user's question, unchanged. Used for display, storage and language
    #: detection — never the normalised form, whose appended English would
    #: drag detection towards English and answer a Hindi question in English.
    original: str
    #: What retrieval searches for.
    normalised: str
    #: Every term that contributed, for audit.
    mappings: tuple[TermMapping, ...] = field(default_factory=tuple)
    #: Detected from `original`.
    language: Language = Language.ENGLISH

    @property
    def was_augmented(self) -> bool:
        return self.normalised != self.original


#: `(canonical English, (variants…))`. Variants are Hindi in Devanagari and
#: Hinglish in Latin; English variants are listed only where a short form
#: needs expanding ("fd" → "fixed deposit").
#:
#: Every canonical term on the left is vocabulary that genuinely appears in
#: Indian retail-banking documents written in English. That is the test for
#: adding a row: if no document would contain the English term, appending it
#: helps nothing.
BANKING_LEXICON: tuple[tuple[str, tuple[str, ...]], ...] = (
    # --- money and charges ------------------------------------------------
    ("interest rate", ("byaj dar", "byaaj dar", "byaj", "byaaj", "ब्याज दर", "ब्याज")),
    ("minimum balance", ("nyuntam balance", "minimum balance", "न्यूनतम बैलेंस", "न्यूनतम शेष")),
    ("average monthly balance", ("ausat balance", "औसत मासिक शेष", "औसत बैलेंस")),
    ("fee", ("shulk", "shulq", "fees", "शुल्क")),
    ("charge", ("charges", "charge", "प्रभार")),
    ("penalty", ("jurmana", "dand", "जुर्माना", "दंड")),
    ("balance", ("balance", "शेष", "बैलेंस")),
    ("limit", ("seema", "सीमा")),
    ("amount", ("rashi", "राशि")),
    # --- product lifecycle ------------------------------------------------
    ("eligibility", ("patrata", "yogyata", "पात्रता", "योग्यता")),
    ("documents", ("dastavez", "dastavej", "kagzat", "kaagzaat", "दस्तावेज", "कागजात")),
    ("tenure", ("avadhi", "अवधि")),
    ("maturity", ("paripakvata", "परिपक्वता", "मैच्योरिटी")),
    ("nominee", ("namiti", "nominee", "नामिती", "नामांकित")),
    ("application", ("aavedan", "avedan", "आवेदन")),
    ("branch", ("shakha", "शाखा")),
    ("statement", ("vivaran", "विवरण", "स्टेटमेंट")),
    ("cheque", ("chek", "चेक")),
    # --- actions ----------------------------------------------------------
    ("withdrawal", ("nikasi", "nikaasi", "निकासी")),
    ("deposit", ("jama", "जमा")),
    ("transfer", ("antaran", "अंतरण", "ट्रांसफर")),
    ("waiver", ("maaf", "maafi", "chhoot", "माफ", "छूट")),
    ("renewal", ("navinikaran", "नवीनीकरण")),
    ("closure", ("band karna", "samapti", "समाप्ति")),
    # --- periods ----------------------------------------------------------
    ("annual", ("varshik", "saalana", "salana", "वार्षिक", "सालाना")),
    ("monthly", ("masik", "mahina", "मासिक", "महीना")),
    ("quarterly", ("traimasik", "त्रैमासिक")),
    # --- generic nouns ----------------------------------------------------
    ("account", ("khata", "khate", "khaata", "खाता", "खाते")),
    ("card", ("kard", "कार्ड")),
    ("loan", ("rin", "karz", "karja", "ऋण", "कर्ज")),
    ("senior citizen", ("varishth nagrik", "वरिष्ठ नागरिक")),
)

_DEVANAGARI_RE = re.compile(r"[ऀ-ॿ]")


def _script_of(term: str) -> str:
    return "devanagari" if _DEVANAGARI_RE.search(term) else "latin"


def _augmentations(lowered: str, original_lower: str) -> list[TermMapping]:
    """Find recognised terms and the English they should contribute.

    `original_lower` is checked separately so an English term already present
    in the question is never appended again — "FD interest rate" should not
    become "FD interest rate interest rate", which would skew keyword scoring
    towards a term the user happened to write twice.
    """
    mappings: list[TermMapping] = []
    seen_english: set[str] = set()

    for english, variants in BANKING_LEXICON:
        if english in original_lower or english in seen_english:
            continue
        for variant in variants:
            if _contains_term(lowered, variant):
                mappings.append(TermMapping(variant, english, _script_of(variant)))
                seen_english.add(english)
                break

    return mappings


def _contains_term(haystack: str, term: str) -> bool:
    """One rule for "is this term mentioned", shared with `topics.py`.

    Latin variants must match as whole words. Without that, the `card` entry's
    "kard" is harmless but `rin` inside "pricing" and `jama` inside a name are
    not — a substring match would append "loan" to a question about pricing.
    Devanagari variants use containment. `phrase_position` holds both rules
    and the reasoning for them; this module deliberately does not keep its own
    copy, because the copy it used to keep drifted from `products_in_text` and
    the two then disagreed about whether "card" contains "rd".
    """
    return phrase_position(haystack, term) >= 0


def _product_augmentations(text: str, original_lower: str) -> list[TermMapping]:
    """Append the canonical English product label for a non-English phrase.

    Reuses `PRODUCT_LABELS` rather than duplicating the product vocabulary.
    Request S's lesson applies: two copies of a table like this disagree, and
    the disagreement is found by a user rather than by a test.
    """
    lowered = text.lower()
    mappings: list[TermMapping] = []

    for label, phrases in PRODUCT_LABELS:
        if label in original_lower:
            # The English label is already there; nothing to add.
            continue
        for phrase in phrases:
            if phrase == label or not _contains_term(lowered, phrase):
                continue
            mappings.append(TermMapping(phrase, label, _script_of(phrase)))
            break

    return mappings


def _drop_subsumed(mappings: list[TermMapping]) -> list[TermMapping]:
    """Remove a generic term already covered by a more specific one.

    Hindi marks grammatical role with postpositions, so "बचत खाते में न्यूनतम
    बैलेंस" legitimately matches four lexicon entries: `बचत खाते` → savings
    account, `न्यूनतम बैलेंस` → minimum balance, and then the bare `खाते` →
    account and `बैलेंस` → balance. Appending all four pushes the generic
    terms into the keyword query twice over and tilts scoring towards
    documents that merely say "account" a lot.

    A term is dropped when its English is a whole-word subset of another
    appended term's English. `account` goes because `savings account`
    contains it; `savings account` stays because nothing contains it.
    """
    englishes = [mapping.english for mapping in mappings]
    kept: list[TermMapping] = []

    for mapping in mappings:
        words = set(mapping.english.split())
        subsumed = any(
            other != mapping.english and words < set(other.split()) for other in englishes
        )
        if not subsumed:
            kept.append(mapping)

    return kept


def normalise_query(text: str, *, language: Language | None = None) -> NormalisedQuery:
    """Build the retrieval query for a question in any supported language.

    `language` may be supplied when the caller already detected it (the UI
    language selector, for instance). Otherwise it is detected from `text`.
    An English question returns unchanged, with no mappings — the common case
    costs one script scan and nothing else.
    """
    from app.services.answers.language import detect_language

    original = text
    stripped = text.strip()
    detected = language or detect_language(stripped)

    if not stripped:
        return NormalisedQuery(original=original, normalised=original, language=detected)

    lowered = stripped.lower()
    mappings = [
        *_product_augmentations(stripped, lowered),
        *_augmentations(lowered, lowered),
    ]

    mappings = _drop_subsumed(mappings)

    if not mappings:
        return NormalisedQuery(original=original, normalised=original, language=detected)

    # Appended once each, in a stable order, after the untouched question.
    additions: list[str] = []
    for mapping in mappings:
        if mapping.english not in additions:
            additions.append(mapping.english)

    return NormalisedQuery(
        original=original,
        normalised=f"{stripped} {' '.join(additions)}",
        mappings=tuple(mappings),
        language=detected,
    )
