"""Find and drop site chrome -- the nav, header and footer lines.

Printing a web page to PDF keeps everything the page shows, and on a banking
site most of what it shows is navigation. The first real import made this
plain: of 17 chunks extracted from one fee-schedule page, six were the string

    Research Investor Abo us

which is the masthead, repeated once per printed page, and most of the rest
were the footer sitemap. Two chunks held anything a reader asked for.

That is not only wasted storage. Those chunks are retrievable, and a nav bar
listing "Savings Account Current Account NRI Accounts Debit Card ... Loan"
shares a token with almost any banking question ever asked, so it scores,
gets quoted, and an answer comes back built out of a menu.

How a line is identified
------------------------
By **frequency alone**. No site's strings are hard-coded here, and none
should be: a rule that knows about one bank's masthead is a rule that fails
on the next bank's, silently, in the direction of letting chrome through.

Two signals, both frequency:

* **Repetition inside one document.** A header prints on every page, so it
  recurs; a sentence about a charge appears once.
* **Recurrence across documents.** A footer is identical on every page of a
  site, so it shows up in document after document, while content does not.

Either is enough on its own. The within-document signal catches a single
imported page with no siblings yet, and the cross-document signal catches a
footer that appears once per document but on all of them.

What is deliberately left alone
-------------------------------
Long lines. A repeated line of real prose is usually a genuine disclosure --
"Terms and conditions as per respective product will apply." recurs honestly
and is a true statement of the bank's. Chrome is short by nature: labels, not
sentences. So length is a guard against over-removal, and the failure this
module prefers is keeping a nav line, not deleting a disclosure.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

__all__ = [
    "CHROME_MAX_CHARS",
    "MIN_DOCUMENTS",
    "MIN_REPEATS_IN_DOCUMENT",
    "boilerplate_lines",
    "strip_chrome",
    "strip_page_chrome",
]

#: A line longer than this is treated as prose and never removed, however
#: often it repeats. Set from the real data: the footer sitemap run on the
#: imported page is 134 characters, so a smaller cap kept the worst offender.
CHROME_MAX_CHARS = 400

#: Appearing this many times inside one document marks a line as furniture.
#: Two is deliberately not enough -- a short heading can legitimately appear
#: twice (a contents entry and the section itself).
MIN_REPEATS_IN_DOCUMENT = 3

#: Appearing in this many distinct documents marks a line as furniture even
#: when it occurs once in each, which is the shape of a footer.
MIN_DOCUMENTS = 3


#: Terminal punctuation, including the Devanagari full stop. A line ending in
#: one of these is a sentence, and a repeated sentence is a disclosure the
#: bank meant to repeat -- not furniture.
_SENTENCE_ENDINGS = ".!?।॥"


def _candidate(line: str) -> str | None:
    """The comparable form of a line, or None if it can never be chrome.

    Two guards against over-removal, because deleting a real disclosure is
    the worse error here:

    * **Length.** Chrome is labels; prose runs long.
    * **Sentence shape.** "Terms and conditions as per respective product
      will apply." recurs on every page of the imported document and is a
      true statement of the bank's. It ends in a full stop; a nav run does
      not. That single character is the difference between furniture and a
      disclosure, and it costs nothing to respect.
    """
    collapsed = " ".join(line.split())
    if not collapsed or len(collapsed) > CHROME_MAX_CHARS:
        return None
    if collapsed[-1] in _SENTENCE_ENDINGS:
        return None
    return collapsed.casefold()


def boilerplate_lines(
    documents: Iterable[Iterable[str]],
    *,
    min_repeats: int = MIN_REPEATS_IN_DOCUMENT,
    min_documents: int = MIN_DOCUMENTS,
) -> frozenset[str]:
    """Lines that look like chrome across the documents given.

    `documents` is an iterable of line-iterables -- one per document. The
    current document should be included; the comparison is frequency, and a
    document is entitled to vote about its own repeated furniture.

    Returned lines are casefolded and whitespace-collapsed, which is the form
    `strip_chrome` compares against.
    """
    document_count: Counter[str] = Counter()
    chrome: set[str] = set()

    for lines in documents:
        within: Counter[str] = Counter()
        for line in lines:
            candidate = _candidate(line)
            if candidate is not None:
                within[candidate] += 1
        for candidate, count in within.items():
            if count >= min_repeats:
                chrome.add(candidate)
            document_count[candidate] += 1

    chrome.update(line for line, count in document_count.items() if count >= min_documents)
    return frozenset(chrome)


def strip_chrome(text: str, boilerplate: frozenset[str]) -> str:
    """Remove boilerplate lines from `text`, leaving everything else as it is.

    Line-for-line. Surviving lines keep their original spelling and spacing --
    this removes, it never rewrites, so a claim quoted from the result is
    still the document's own words.
    """
    if not boilerplate:
        return text

    kept = [line for line in text.splitlines() if _candidate(line) not in boilerplate]
    # Collapse the runs of blank lines that removal leaves behind, so the
    # chunker does not split on a gap that is an artefact of this function.
    out: list[str] = []
    for line in kept:
        if not line.strip() and (not out or not out[-1].strip()):
            continue
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out)


def strip_page_chrome(pages: list[str]) -> list[str]:
    """Remove chrome from a document's pages, using the pages as the corpus.

    An extractor emits one segment per PDF page, and a printed web page
    repeats its masthead and footer on every one of them. Those pages are
    therefore the most direct frequency sample available, and they need no
    database query: a header on six of seventeen pages is self-evidently
    furniture.

    Fewer than `MIN_DOCUMENTS` pages and nothing is removed. There is not
    enough repetition to call anything furniture, and guessing from two
    samples would eventually delete a short real heading.
    """
    if len(pages) < MIN_DOCUMENTS:
        return list(pages)
    chrome = boilerplate_lines(page.splitlines() for page in pages)
    return [strip_chrome(page, chrome) for page in pages]
