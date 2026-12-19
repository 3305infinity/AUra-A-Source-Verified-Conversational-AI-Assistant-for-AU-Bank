"""The banking product vocabulary, in one place.

This table was previously private to `nodes.py`, where it labelled comparison
columns. Request T needs the same vocabulary for a second job — working out
what "it" refers to in a follow-up question — and two copies of a list like
this drift. Request S taught that lesson expensively: a duplicated
classification rule set disagreed on one URL in 3,403 and let a third-party
insurance page through as AU Bank content.

So there is one table, and both callers import it.

Matching is plain substring containment on lowercased text, which is the right
level of cleverness here. A label is only ever applied because a document or a
user actually wrote those words; nothing is inferred from a synonym the corpus
does not use. The cost is that an unlisted product is invisible to both
callers, which shows up as a comparison column that does not appear and a
pronoun that does not resolve — both visible, neither wrong.
"""

from __future__ import annotations

import re

__all__ = ["PRODUCT_LABELS", "phrase_position", "products_in_text"]

#: `(canonical label, phrases that mean it)`. Order is significant: the first
#: matching label wins for a given phrase, and the longer, more specific
#: phrases are listed inside each entry so "savings bank account" is not
#: reported merely as "savings account" by accident of ordering.
#: Every phrase is lower-cased before matching, and the canonical label is
#: always ENGLISH regardless of which script the phrase came from. That is what
#: lets a follow-up cross languages: "Tell me about the debit card" followed by
#: "इसका शुल्क क्या है?" resolves to the same `debit card` referent, because
#: both sides of the comparison are canonical labels rather than raw text.
#:
#: Devanagari phrases are matched by plain containment like the rest. The `\b`
#: problem recorded in `answers/scope.py` does not arise here — there is no
#: word-boundary assertion to fail — which is precisely why this table uses
#: substring matching rather than regexes.
PRODUCT_LABELS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "savings account",
        (
            "savings account",
            "savings bank account",
            # Hinglish. "bachat khata" is the everyday spoken form; the
            # oblique "khate" appears in "bachat khate mein".
            "bachat khata",
            "bachat khate",
            "saving khata",
            # Devanagari.
            "बचत खाता",
            "बचत खाते",
            "बचत बैंक खाता",
        ),
    ),
    ("current account", ("current account", "chalu khata", "चालू खाता", "चालू खाते")),
    ("salary account", ("salary account", "salary khata", "वेतन खाता")),
    (
        "fixed deposit",
        (
            "fixed deposit",
            "term deposit",
            # "FD" is how almost everyone actually refers to this, in all
            # three registers. Its absence meant "Mujhe FD ke interest rates
            # batao" resolved to no product at all.
            "fd",
            "f.d.",
            "sawadhi jama",
            "सावधि जमा",
            "एफडी",
            "फिक्स्ड डिपॉजिट",
        ),
    ),
    (
        "recurring deposit",
        ("recurring deposit", "rd", "r.d.", "आवर्ती जमा", "आरडी"),
    ),
    (
        "credit card",
        ("credit card", "credit kard", "क्रेडिट कार्ड"),
    ),
    (
        "debit card",
        ("debit card", "debit kard", "डेबिट कार्ड"),
    ),
    (
        "home loan",
        (
            "home loan",
            "housing loan",
            "ghar ka loan",
            "ghar loan",
            "makan loan",
            "गृह ऋण",
            "होम लोन",
            "घर का कर्ज",
        ),
    ),
    (
        "personal loan",
        ("personal loan", "vyaktigat rin", "व्यक्तिगत ऋण", "पर्सनल लोन"),
    ),
    (
        "car loan",
        (
            "car loan",
            "auto loan",
            "vehicle loan",
            "gaadi loan",
            "gaadi ka loan",
            "कार लोन",
            "वाहन ऋण",
        ),
    ),
    ("gold loan", ("gold loan", "sone ka loan", "swarn rin", "स्वर्ण ऋण", "गोल्ड लोन")),
    ("locker", ("locker", "safe deposit")),
)


_DEVANAGARI_RE = re.compile(r"[ऀ-ॿ]")


def phrase_position(haystack_lower: str, phrase: str) -> int:
    """Where `phrase` occurs in already-lowercased `haystack_lower`, or -1.

    The single matching rule for this vocabulary, used by `products_in_text`
    here and by the normaliser in `multilingual.py`. One rule, because the two
    callers disagreeing about what counts as a mention is exactly the class of
    bug the module docstring above is about.

    Three cases, and the middle one is the one that bites:

    * **Devanagari** — plain containment. Hindi postpositions attach to the
      noun ("बचत खाते में"), and a word-boundary assertion cannot see past a
      combining mark anyway, for the reason recorded in `answers/scope.py`.
    * **Short Latin forms** — bounded by non-alphanumerics. This table holds
      "rd", "fd" and "f.d." because that is how people write them, and plain
      containment finds "rd" inside the word "card": every question about a
      debit card was also a question about a recurring deposit. Measured, not
      theorised — `scripts/evaluate_multilingual.py` reported it.
      `\\b` is not usable: "f.d." ends in a non-word character, so a trailing
      `\\b` could never match at the end of a sentence.
    * **Multi-word Latin phrases** — containment. "savings account" is
      specific enough that nothing is gained by bounding it, and bounding it
      would lose "savings accounts".

    An optional plural suffix is allowed on the bounded form so "lockers" and
    "FDs" still match, which containment gave for free.
    """
    if not phrase:
        return -1
    if _DEVANAGARI_RE.search(phrase) or " " in phrase:
        return haystack_lower.find(phrase)
    match = re.search(rf"(?<![0-9a-z]){re.escape(phrase)}(?:s|es)?(?![0-9a-z])", haystack_lower)
    return match.start() if match else -1


def products_in_text(text: str) -> tuple[str, ...]:
    """Product labels named in `text`, in the order they appear.

    Ordered by position rather than by the table, because a caller resolving
    "the other one" needs to know which product was mentioned first and which
    second. Each label is reported once even if the text repeats it.
    """
    if not text:
        return ()

    lowered = text.lower()
    hits: list[tuple[int, str]] = []
    for label, phrases in PRODUCT_LABELS:
        positions = [phrase_position(lowered, phrase) for phrase in phrases]
        found = [position for position in positions if position >= 0]
        if found:
            hits.append((min(found), label))

    hits.sort(key=lambda item: item[0])
    return tuple(label for _, label in hits)
