"""Sentence splitting, shared by everything in the answer stack.

This existed three times as a copy-pasted regex — in `providers/extractive.py`,
`entailment.py` and `sanitise.py` — with a comment in one of them noting that
it "matches the splitter" in another. They did match. They were all wrong in
the same way, and because the grounding gate is one of the three, fixing only
the provider would have made things worse rather than better: the provider
would quote a longer sentence than the gate could find in the evidence, and
the claim would be rejected as unsupported.

**The defect.** The regex was:

    (?<=[.!?।])\\s+|\\n+

which splits after *any* period followed by whitespace. In Indian banking text
the most common token before a number is `Rs.`, so:

    "The annual debit card fee is Rs. 199."

split into `"The annual debit card fee is Rs."` and `"199."`. The provider's
25-character minimum then discarded the second fragment as a heading, and the
answer became:

    "The annual debit card fee is Rs."

A grammatically complete sentence, correctly cited, quoted verbatim from a
real document — and with the amount removed. That is worse than an abstention:
it reads like an answer, it passes every grounding check, and the one fact the
user asked for is gone. For an assistant whose questions are almost entirely
fees, rates, limits and charges, this sat on the main path of nearly every
answer.

**The fix.** A period is only a sentence boundary when the word in front of it
is not an abbreviation. `Rs.`, `No.`, `Pvt.`, `i.e.` and single-letter
initials are not boundaries. Everything else behaves exactly as before,
including the Devanagari danda and the newline rule.

The trade-off is deliberate and one-directional: a sentence genuinely ending
in `etc.` now joins the sentence after it. Two sentences quoted together are
still verbatim, still cited, and still true. A truncated amount is not.
"""

from __future__ import annotations

import re

__all__ = ["ABBREVIATIONS", "split_sentences"]

#: Candidate boundaries: whitespace after terminal punctuation, or a line
#: break. The Devanagari danda (।) ends a Hindi sentence and is invisible to a
#: purely Latin splitter, so it is listed explicitly.
_CANDIDATE_RE = re.compile(r"(?<=[.!?।])\s+|\n+")

#: Trailing run of letters immediately before a period.
_WORD_BEFORE_DOT_RE = re.compile(r"([^\W\d_]+)$", re.UNICODE)

#: Words that take a trailing period without ending a sentence. Kept small and
#: specific to the documents this system reads — currency, honorifics, company
#: suffixes and the handful of Latin abbreviations that appear in terms and
#: conditions. A list that tried to be exhaustive would start merging real
#: sentences for no gain.
ABBREVIATIONS = frozenset(
    {
        # currency and enumeration — the ones that actually caused the bug
        "rs",
        "re",
        "no",
        "nos",
        "sr",
        # honorifics
        "mr",
        "mrs",
        "ms",
        "dr",
        "prof",
        "jr",
        # company suffixes, common in bank document footers
        "ltd",
        "pvt",
        "co",
        "inc",
        "corp",
        # latin and general
        "etc",
        "eg",
        "ie",
        "vs",
        "viz",
        "approx",
        "est",
        "fig",
        "vol",
        "pp",
        "am",
        "pm",
    }
)


def _ends_an_abbreviation(text: str, dot_index: int) -> bool:
    """Is the period at `dot_index` part of an abbreviation rather than an end?

    Single letters count, which is what makes `i.e.`, `e.g.` and initials such
    as `A. Kumar` work: the run of letters before the final dot is one
    character long.

    A period after digits is always a real boundary — `"...is 199. The next"`
    must split, or two sentences merge every time a figure ends one.
    """
    match = _WORD_BEFORE_DOT_RE.search(text[:dot_index])
    if match is None:
        return False
    word = match.group(1).lower()
    return len(word) == 1 or word in ABBREVIATIONS


def split_sentences(text: str) -> list[str]:
    """Split `text` into stripped, non-empty sentences.

    Returns the pieces verbatim apart from surrounding whitespace, so a caller
    quoting one of them is still quoting the source document exactly.
    """
    if not text or not text.strip():
        return []

    pieces: list[str] = []
    start = 0

    for match in _CANDIDATE_RE.finditer(text):
        boundary = match.start()
        # The character immediately before the boundary decides it. Checking
        # the text rather than which alternative matched keeps "Rs.\n199"
        # joined as well as "Rs. 199".
        if boundary > 0 and text[boundary - 1] == "." and _ends_an_abbreviation(text, boundary - 1):
            continue
        piece = text[start:boundary].strip()
        if piece:
            pieces.append(piece)
        start = match.end()

    tail = text[start:].strip()
    if tail:
        pieces.append(tail)

    return pieces
