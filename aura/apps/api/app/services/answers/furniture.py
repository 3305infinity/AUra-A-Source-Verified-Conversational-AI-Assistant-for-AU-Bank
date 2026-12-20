"""Telling a page's furniture apart from the things a page asserts.

A web page carries two kinds of text. One kind makes statements -- "the annual
fee is Rs. 199", "fees are exclusive of GST". The other kind only *labels*
things: the navigation bar, the tab strip, the table of contents, the section
headings. Both end up in the same extracted chunk, and to a lexical matcher
they look identical.

The defect this exists for
--------------------------
Asked

    What savings accounts do you offer?

the assistant answered, with a citation to a real AU Bank schedule of charges:

    Savings Account Current Account NRI Accounts Debit Card Trade Finance and
    Services Loan

That line is the site's primary navigation menu. It names no account, states
no fact and answers no question, and quoting it with a page number made it
look like the bank's own published list of products.

Why the existing guards did not catch it
----------------------------------------
Four of them had a go, and the reason each missed is worth keeping:

* `ingestion/chrome.py` exists to delete exactly this line, and its docstring
  even quotes it. It identifies furniture by **frequency** -- three
  repetitions inside one document, or presence in three separate documents --
  on the principle that no site's strings should be hard-coded. That is the
  right principle and it cannot help here: in the corpus as imported this menu
  appears once, in one document, so neither threshold is reachable. A
  frequency rule needs a crowd. This module is the same idea applied to a
  single line's *shape*, and the two are complementary rather than
  alternatives -- which is why this one runs at answering time, after
  ingestion has already had its go.
* The 25-character floor in the extractive provider treats a short line as a
  heading. The menu is 89 characters -- a nav bar is long precisely because it
  lists everything.
* `_is_structure` (then named `_is_structural_markdown`) rejects Markdown
  syntax: `###`, `|---|`, bare
  bullets. This chunk came from an HTML page rendered to plain text, so the
  menu has no syntax to recognise. Structure that was *formatting* is
  detectable; structure that was *layout* is not.
* The relevance guard in `relevance.py` requires coverage of the question's
  terms plus one discriminating term. Measured against the ten passages
  actually retrieved, the question "What savings accounts do you offer?" has
  three content terms -- `savings`, `accounts`, `offer`. `savings` is in
  almost every passage so it discriminates nothing; `offer` is in none of
  them, because documents list products rather than offering them. That leaves
  the menu, which is the one line in the whole evidence set containing both
  `savings` and the plural `accounts`, clearing coverage at two of three and
  carrying a discriminating term while doing it. It did not sneak past the
  guard on a technicality; it was the single best lexical match available.

So no amount of counting words fixes this. The menu wins on words. What
separates it from an answer is what kind of text it is.

The rule
--------
A line is furniture when it is a run of **labels** rather than a statement:
every word of it is capitalised or a function word, it contains no figure, and
it carries no sentence punctuation. That is what a nav bar, a tab strip, a
breadcrumb, a category list and a heading all look like, and what a sentence
does not.

Each condition is doing real work, and dropping any one of them breaks a case
that exists in the corpus:

* **No digits.** `Service Fee applicable from 5th Apr 2026` is Title Case for
  its first two words and is a genuine statement. More generally the answers
  that matter here are fees, rates, limits and dates, and every one of them
  carries a figure. Any line with a number in it is left alone, so this rule
  cannot remove a fee from an answer.
* **No sentence punctuation.** A full stop, comma, colon, semicolon, question
  mark or bracket means the line is composing a thought rather than naming
  one.
* **No lowercase content word.** `Download PDF for all Savings Account service
  fees and charges` is page chrome too, but it reads as prose, and the moment
  this rule starts guessing at prose it starts deleting answers. It is left to
  the relevance guard, which already drops it. Likewise `pdf-icon Imperial
  Savings Account` stays, because a line naming one specific product variant
  is exactly the evidence a product question needs.

What this deliberately does not do
----------------------------------
It does not run on scripts without letter case. A Devanagari heading is
indistinguishable from a Devanagari sentence by this test, so Hindi and the
other Indic-script documents in the corpus are exempt and keep their previous
behaviour. That is a real gap, recorded here rather than papered over.

It also makes no judgement about *truth*. Furniture is often perfectly
accurate -- the nav menu really does list the bank's product categories. The
claim being made is narrower: a label cannot by itself support a factual
statement attributed to the bank, because a label does not state anything.

Direction of effect
-------------------
One way only. Every line this matches was previously eligible to become a
claim and is now not, so the assistant abstains strictly more often than
before. No threshold was moved and nothing was loosened to make a case pass.
"""

from __future__ import annotations

import re

__all__ = ["FUNCTION_WORDS", "is_page_furniture"]

#: Short joining words that appear inside a label without making it prose:
#: "Terms & Conditions", "Trade Finance and Services", "Schedule of Charges".
#: Kept deliberately small -- it is a list of grammatical glue, not a stop
#: list, and every addition widens what counts as furniture.
FUNCTION_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "at",
        "by",
        "for",
        "from",
        "in",
        "of",
        "on",
        "or",
        "the",
        "to",
        "with",
    }
)

#: Punctuation that only appears when a line is building a sentence. A hyphen,
#: slash and ampersand are excluded on purpose: "Terms & Conditions" and
#: "Eligibility Criteria - Minimum Balance Requirement" are headings.
_SENTENCE_PUNCTUATION_RE = re.compile(r"[.,;:?!()\[\]।]")

#: Any digit, in any of the scripts the corpus uses.
_DIGIT_RE = re.compile(r"\d", re.UNICODE)

#: A run of letters, apostrophes and hyphens -- one word, for casing purposes.
#: The curly apostrophe is spelled with an escape because extracted web text
#: uses it and a literal one trips the ambiguous-character lint.
_WORD_RE = re.compile("[^\\W\\d_](?:[^\\W\\d_'\u2019\\-]*)", re.UNICODE)


def is_page_furniture(line: str) -> bool:
    """True when `line` is a label, menu or heading rather than a statement.

    See the module docstring for why each condition is there. Returns False
    for anything it cannot judge -- an empty line, a line with no cased
    letters, a line with no words at all -- because the safe default here is
    to let the other guards decide rather than to delete evidence.
    """
    stripped = line.strip()
    if not stripped:
        return False

    if _DIGIT_RE.search(stripped):
        return False

    if _SENTENCE_PUNCTUATION_RE.search(stripped):
        return False

    words = _WORD_RE.findall(stripped)
    if len(words) < 2:
        # One word is a heading too, but it is also far below the provider's
        # length floor, so there is nothing here worth a special case.
        return False

    cased = False
    for word in words:
        if word.lower() in FUNCTION_WORDS:
            continue
        first = word[0]
        # A script without case -- Devanagari, Tamil, Gujarati -- tells us
        # nothing, so it cannot be evidence either way and the line is left
        # alone entirely.
        if first.lower() == first.upper():
            return False
        if first.islower():
            return False
        cased = True

    # All function words and nothing else ("and of the") is not a label; it is
    # a fragment, and the relevance guard will drop it on its own terms.
    return cased
