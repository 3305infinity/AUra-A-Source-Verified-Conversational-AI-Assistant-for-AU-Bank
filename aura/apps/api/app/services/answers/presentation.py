"""How a verified claim is laid out, without changing what it says.

The transcript that prompted this read like damaged data:

    | Minimum quarterly balance, Example Everyday Savings | 4,321 … | ###
    Debit card charges Eligibility for an Example Everyday Savings account
    requires the applicant to | Replacement card, Example Classic | 77 … |

Three separate problems, none of them in the evidence:

1. **Claims were joined with a single space.** The extractive provider quotes
   whatever the document says, and a fee schedule says it in a table. Two
   Markdown table rows concatenated onto one line are not a table, not a
   sentence, and not parseable as either -- so the renderer showed the pipes
   raw and the answer looked corrupt.
2. **A claim can end mid-sentence**, because the sentence it was cut from
   spanned a chunk boundary. "…requires the applicant to" is the source text,
   faithfully quoted and visibly incomplete.
3. **Nothing said which of those was happening**, so a reader could not tell
   a layout bug from a document that genuinely reads that way.

## The line this module will not cross

It changes *separators and indicators*. It never changes claim text.

That restriction is not fastidiousness. Every claim carries `verbatim`, and
the extractive provider sets it `True` because the words are the document's
own. Rewriting `| A | B |` into `A — B` would read better and would make
`verbatim` a lie, which matters the moment someone quotes AUra back at a
bank. Completing "…requires the applicant to" would be worse: that sentence
would then be model-generated text wearing a citation.

So a truncated claim is *flagged*, not finished, and a table row is *placed*
on its own line, not reformatted.
"""

from __future__ import annotations

import re
from itertools import pairwise

__all__ = [
    "begins_mid_sentence",
    "is_table_row",
    "is_truncated",
    "layout_claims",
]

#: A GFM table row: starts with a pipe, ends with one, has a cell between.
#: Matched on the whole stripped claim, so prose that merely contains a pipe
#: is not caught.
_TABLE_ROW_RE = re.compile(r"^\|.*\|$")

#: The delimiter line (`|---|:--:|`). Structure, never content -- a claim that
#: is only this says nothing and must not be laid out as though it did.
_DELIMITER_RE = re.compile(r"^\|?[\s:|-]+\|?$")

#: Terminal punctuation, including the Devanagari full stop and the Arabic
#: question mark, so a Hindi claim is not reported as truncated for ending the
#: way Hindi sentences end.
_TERMINATORS = ".!?:;।॥…؟"

#: Closing marks that may follow the terminator: quotes, brackets, the
#: citation markers the answer layer appends. Both the straight and the
#: curly apostrophe, because retrieved documents use whichever their author
#: typed.
_TRAILING = "\"')]}’”»"  # noqa: RUF001 - quote marks, not identifiers


def is_table_row(text: str) -> bool:
    """True when this claim is a row lifted out of a Markdown table."""
    stripped = text.strip()
    if "\n" in stripped or "\r" in stripped:
        # Already a multi-line block. It carries its own structure and must
        # not be treated as a fragment to be grouped with its neighbours.
        return False
    return bool(_TABLE_ROW_RE.match(stripped)) and not _DELIMITER_RE.match(stripped)


def is_truncated(text: str) -> bool:
    """True when this claim stops mid-sentence.

    A table row is never truncated: it ends with a pipe because that is how a
    row ends, not because anything was cut off. Nor is a bullet or a heading,
    which do not take terminal punctuation either.

    This is a heuristic about *punctuation*, and it is deliberately the
    conservative direction: a claim wrongly flagged as continuing shows an
    extra indicator, while one wrongly passed as complete presents a severed
    sentence as a whole statement.
    """
    stripped = text.strip().rstrip(_TRAILING).rstrip()
    if not stripped:
        return False
    if is_table_row(text):
        return False
    if stripped.startswith("#") or stripped.startswith(("-", "*", ">")):
        return False
    return stripped[-1] not in _TERMINATORS


#: Opening marks a whole sentence may legitimately begin with.
_LEADING = "\"'([{‘“«"  # noqa: RUF001 - quote marks, not identifiers

#: An elision the text already announces. Nothing is added in front of one.
_ELIDED = ("…", "...")


def begins_mid_sentence(text: str) -> bool:
    """True when this claim starts part-way through a sentence.

    The companion to `is_truncated`, catching the opposite injury. A chunk cut
    in the wrong place loses its *head* as well as its tail: the demo showed

        nk waives the annual maintenance charge for account holders aged 60

    which is the back half of "Example Bank waives…". Chunking snaps its
    overlap to a word boundary now, but chunks written before that fix keep
    the damage, and a reader seeing `nk waives` cannot tell whether the
    document says something strange or the pipeline cut it badly.

    The signal is a lowercase first letter. Under the extractive provider a
    claim *is* a span lifted from a chunk, so one that does not begin the way
    a sentence begins is almost certainly a continuation of one.

    Three kinds of claim are never flagged:

    * **Table rows**, which open with a pipe and whose first cell is as often
      lowercase as not.
    * **Bullets and headings**, which are list structure rather than prose and
      routinely start lowercase in a fee schedule.
    * **Uncased scripts**, Devanagari among them. There is no equivalent
      signal there, and `str.islower()` is already False for every Devanagari
      letter, so Hindi claims fall out unflagged without a special case. That
      is the conservative direction: a missed indicator on a cut Hindi
      sentence is a smaller harm than an indicator on every whole one.

    Text that already opens with an ellipsis is also left alone. It is
    announcing the elision itself -- whether the document's own or an earlier
    one in the pipeline -- and a second marker in front of it would say the
    same thing twice.

    Measured against the 244 claims stored in the development database on
    19 Dec 2026: it fires on exactly two distinct texts, and both are really
    severed ("nk waives..." and "for a real charge by a reader..."). No false
    positive. The rate is worth re-checking if the extractive provider ever
    starts emitting fragments deliberately.
    """
    if is_table_row(text):
        return False
    stripped = text.strip()
    if stripped.startswith(_ELIDED):
        return False
    if stripped.startswith("#") or stripped.startswith(("-", "*", ">")):
        return False
    stripped = stripped.lstrip(_LEADING).lstrip()
    if not stripped:
        return False
    return stripped[0].islower()


def layout_claims(texts: list[str] | tuple[str, ...]) -> str:
    """Lay claims out as Markdown blocks, leaving every character alone.

    Consecutive table rows are kept on adjacent lines so they stay one block
    and a client can recognise them as a group; everything else is separated
    by a blank line so each claim is its own paragraph. The previous single
    space is what turned a fee table into the run-on above.

    No header row is synthesised for a group of rows, even though that is
    what would make GFM render it as a table. A header AUra invented would
    label the bank's own figures with column names the bank never wrote.
    """
    kept = [text.strip() for text in texts if text and text.strip()]
    if not kept:
        return ""

    out = kept[0]
    for previous, current in pairwise(kept):
        both_rows = is_table_row(previous) and is_table_row(current)
        out += ("\n" if both_rows else "\n\n") + current
    return out
