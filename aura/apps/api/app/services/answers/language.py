"""Language detection and the number-preservation guarantee.

AUra answers in English, Hindi or Hinglish. The detection is script-based and
deliberately simple — Devanagari present means Hindi, romanised Hindi markers
mean Hinglish, otherwise English — because the consequences of getting it
wrong are small (an answer in the wrong language) while the consequences of a
heavyweight dependency are not.

**When detection is uncertain, English wins.** Stated in the requirements and
implemented literally: a question with no Devanagari and no clear Hinglish
marker is English, even if it might be something else.

The part that matters far more than detection is `facts_preserved`. Whatever a
provider does with phrasing, the numbers must survive it. A translation layer
that renders "199 rupees" as "299 रुपये" has produced a fluent, confident,
wrong answer about money — and fluency is exactly what stops a reader
checking. So every number in a generated claim is re-extracted and compared
against the source text, and a mismatch fails the claim rather than shipping
it.

Note that this works on *normalised* values, so a Hindi answer writing
`१९९ रुपये` for evidence saying `Rs 199` passes: same number, different
script. That is a translation doing its job, and the check must not punish it.
"""

from __future__ import annotations

import re

from app.services.answers.base import Language
from app.services.answers.facts import Fact, extract_facts

__all__ = ["detect_language", "facts_preserved", "missing_facts"]

_DEVANAGARI_RE = re.compile(r"[ऀ-ॿ]")

#: Romanised Hindi function words. Chosen to be ones that are not also common
#: English words — "hai", "kya", "kitna" carry no English reading, whereas
#: "me" or "to" would produce constant false positives.
_HINGLISH_MARKERS: tuple[str, ...] = (
    "kya",
    "kitna",
    "kitni",
    "kaise",
    "kaisa",
    "hai",
    "hain",
    "nahi",
    "nahin",
    "karna",
    "karne",
    "kare",
    "mujhe",
    "aapka",
    "aapke",
    "mera",
    "meri",
    "kitne",
    "lagta",
    "lagega",
    "milega",
    "chahiye",
    "batao",
    "bataye",
    "shulk",
    "khata",
    # A calculator question carries its own vocabulary, and the first pass
    # missed all of it: "10 lakh ke home loan par EMI kitni banegi 8.5% par
    # 20 saal ke liye?" scored a single marker among twelve words and was
    # classified English, so a Hinglish question got an English refusal
    # wording. Every word below has no English reading at all — "lakh" and
    # "crore" are deliberately absent, because Indian English uses both.
    "banega",
    "banegi",
    "hoga",
    "hogi",
    "saal",
    "mahine",
    "liye",
    "sakta",
    "sakti",
    "sakte",
    "kaun",
    "kaunsa",
    "kaunse",
    "konsa",
    "konse",
    "kyun",
    "kyon",
    "zaroori",
    "jaruri",
    "zaruri",
    "bataiye",
    "jankari",
    "jaankari",
    "wala",
    "wali",
    "milti",
    "milte",
    "lagenge",
    "lagti",
    "hota",
    "hoti",
)

_WORD_RE = re.compile(r"[a-z]+")


def detect_language(text: str) -> Language:
    """Classify `text` as English, Hindi or Hinglish.

    Devanagari anywhere means Hindi: a question mixing scripts is still being
    asked in Hindi, and answering in Hindi is the right response.
    """
    if not text or not text.strip():
        return Language.ENGLISH

    if _DEVANAGARI_RE.search(text):
        return Language.HINDI

    words = _WORD_RE.findall(text.lower())
    if not words:
        return Language.ENGLISH

    markers = sum(1 for word in words if word in _HINGLISH_MARKERS)
    # Two markers, or one in a short question. A single "hai" in a long
    # English sentence is more likely a name or a typo than a language.
    if markers >= 2 or (markers == 1 and len(words) <= 6):
        return Language.HINGLISH

    return Language.ENGLISH


def missing_facts(generated: str, sources: list[str]) -> tuple[Fact, ...]:
    """Facts asserted in `generated` that no source text supports.

    The direction is deliberate: it checks what the answer *claims*, not what
    the sources contain. An answer may legitimately omit a number; it may
    never introduce one.
    """
    source_facts: list[Fact] = []
    for text in sources:
        source_facts.extend(extract_facts(text))

    unmatched: list[Fact] = []
    for fact in extract_facts(generated):
        if not any(fact.same_as(candidate) for candidate in source_facts):
            unmatched.append(fact)
    return tuple(unmatched)


def facts_preserved(generated: str, sources: list[str]) -> bool:
    """Whether every number and date in `generated` survives from `sources`.

    Script-independent: `१९९` matches `199`, because both normalise to the
    same value. A translation may change the digits' appearance; it may not
    change their meaning.
    """
    return not missing_facts(generated, sources)
