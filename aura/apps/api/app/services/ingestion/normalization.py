"""Text normalisation, hashing and script detection.

Normalisation exists for two different jobs and they need different strengths:

* **Storage normalisation** (`normalize_text`) is conservative. It fixes
  encoding artefacts and collapses runs of whitespace, but preserves line
  structure, because paragraph and line breaks are what the chunker uses to
  find clean boundaries.

* **Hash normalisation** (`content_fingerprint`) is aggressive. It strips *all*
  whitespace variation and lowercases nothing — case is meaningful in rates and
  product names — so that two fetches of the same page produce the same hash
  even when the server reflows the HTML. Phase 2 Step 8 requires a *stable*
  content hash; hashing raw bytes would mark a page as changed on every fetch
  if it carries a timestamp, a CSRF token or a rotating ad slot, and that would
  re-embed the whole corpus daily for no reason.

Script detection is script detection, not language identification. A Devanagari
run means Hindi with high confidence; Latin script means "probably English" and
**Hinglish written in Latin script will be reported as `en`**. That limitation
is real and is stated here rather than papered over with a label the data does
not support.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date

#: Characters that carry no meaning in extracted text but vary between
#: extractions: zero-width joiners, BOMs, soft hyphens, directional marks.
_INVISIBLE = re.compile(r"[­​-‏‪-‮﻿⁠]")

#: C0/C1 control characters except tab and newline.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")

#: Runs of spaces/tabs (not newlines).
_HORIZONTAL_WS = re.compile(r"[^\S\n]+")

#: Three or more newlines collapse to a paragraph break.
_EXCESS_NEWLINES = re.compile(r"\n{3,}")

#: Any whitespace at all, for the fingerprint.
_ANY_WS = re.compile(r"\s+")

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_LATIN = re.compile(r"[A-Za-z]")

#: Below this many letters, a script verdict is noise.
_MIN_CHARS_FOR_SCRIPT = 12
#: Share of letters in one script needed to call it.
_SCRIPT_THRESHOLD = 0.6


def normalize_text(text: str) -> str:
    """Normalise extracted text for storage and chunking.

    NFC composition matters for Devanagari: the same visible string can arrive
    decomposed or composed depending on the extractor, and un-normalised forms
    compare unequal, hash differently and tokenise differently.
    """
    if not text:
        return ""
    normalized = unicodedata.normalize("NFC", text)
    normalized = _INVISIBLE.sub("", normalized)
    normalized = _CONTROL.sub("", normalized)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    # Horizontal whitespace only — newlines are structure, not noise.
    normalized = _HORIZONTAL_WS.sub(" ", normalized)
    normalized = _EXCESS_NEWLINES.sub("\n\n", normalized)
    # Strip trailing spaces per line without disturbing the line count.
    normalized = "\n".join(line.rstrip() for line in normalized.split("\n"))
    return normalized.strip()


def canonical_for_hashing(text: str) -> str:
    """Reduce text to the form used for change detection.

    All whitespace becomes a single space. Case and punctuation are preserved:
    "7.25%" and "7.75%" must hash differently, and so must "Savings" and
    "savings" in a title.
    """
    if not text:
        return ""
    normalized = unicodedata.normalize("NFC", text)
    normalized = _INVISIBLE.sub("", normalized)
    normalized = _CONTROL.sub("", normalized)
    return _ANY_WS.sub(" ", normalized).strip()


def content_fingerprint(text: str) -> str:
    """Stable sha256 of normalised content, as 64 lowercase hex characters."""
    return hashlib.sha256(canonical_for_hashing(text).encode("utf-8")).hexdigest()


def bytes_fingerprint(payload: bytes) -> str:
    """sha256 of raw bytes. For files, where the bytes *are* the content."""
    return hashlib.sha256(payload).hexdigest()


def detect_script_language(text: str) -> str | None:
    """Best-effort script detection. Returns "hi", "en" or None.

    Returns None rather than guessing when the sample is too short or mixed.
    `None` means "not detected" and must never be read as "English" — an
    unlabelled chunk is honest; a wrongly labelled one is not.

    Known limitation: Hinglish in Latin script ("FD ka interest rate") is
    reported as "en", because this inspects characters, not vocabulary.
    """
    if not text:
        return None

    devanagari = len(_DEVANAGARI.findall(text))
    latin = len(_LATIN.findall(text))
    total = devanagari + latin
    if total < _MIN_CHARS_FOR_SCRIPT:
        return None

    if devanagari / total >= _SCRIPT_THRESHOLD:
        return "hi"
    if latin / total >= _SCRIPT_THRESHOLD:
        return "en"
    return None


def truncate_for_log(text: str, limit: int = 120) -> str:
    """Shorten a string for an operator-facing message.

    Never use this on document content: redaction in `core/logging.py` is the
    control for that, and a truncated PAN is still a PAN prefix. This is for
    URLs and error strings.
    """
    collapsed = _ANY_WS.sub(" ", text).strip()
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1] + "…"


#: "w.e.f. 01.04.2026", "with effect from 1 April 2026", "Effective: 2026-04-01"
_EFFECTIVE_DATE_PATTERNS = (
    re.compile(
        r"(?:w\.?e\.?f\.?|with effect from|effective(?:\s+from)?)\s*:?\s*"
        r"(\d{4})-(\d{2})-(\d{2})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:w\.?e\.?f\.?|with effect from|effective(?:\s+from)?)\s*:?\s*"
        r"(\d{1,2})[/\-.\s](\d{1,2})[/\-.\s](\d{2,4})",
        re.IGNORECASE,
    ),
)


def find_effective_date(text: str) -> date | None:
    """Find a declared "with effect from" date, or None.

    Bank fee schedules and rate cards state when they take effect, and that
    date decides which of two stored versions actually answers a question. It
    is worth capturing — but only when the document says it plainly.

    Deliberately conservative:

    * Only matches text that explicitly announces an effective date. A bare
      date anywhere on the page is ignored, because a "last reviewed" stamp or
      a copyright year would otherwise be read as the effective date.
    * Day-first (`01.04.2026` is 1 April) — Indian convention, matching the
      documents this parses. ISO `YYYY-MM-DD` is matched first and separately,
      so it is never misread day-first.
    * Returns None on an impossible date rather than guessing. A wrong
      effective date on a fee schedule is worse than no date at all, because
      it reads as authoritative.
    """
    for pattern in _EFFECTIVE_DATE_PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        groups = match.groups()
        try:
            if len(groups[0]) == 4:
                year, month, day = int(groups[0]), int(groups[1]), int(groups[2])
            else:
                day, month, year = int(groups[0]), int(groups[1]), int(groups[2])
                if year < 100:
                    # Two-digit years: assume this century. Ambiguous by
                    # nature, which is why only an explicit "w.e.f." context
                    # reaches this branch at all.
                    year += 2000
            return date(year, month, day)
        except ValueError:
            continue
    return None
