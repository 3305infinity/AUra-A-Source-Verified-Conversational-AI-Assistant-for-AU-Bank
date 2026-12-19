"""PDF extraction, page- and section-aware.

Page numbers are preserved on every segment (1-indexed, matching what a reader
sees) so that a citation can later say "page 7" truthfully.

Scanned pages are reported rather than hidden. A page that yields no text is
almost always an image-only scan; it produces a `SCANNED_PAGE_NO_TEXT` warning,
so a document that extracts 2 of 40 pages is visibly degraded instead of quietly
looking fine. Cook_GPT silently skipped these.

OCR is optional and failure is never fatal: when a page has no text and OCR is
enabled, we try it; if OCR is off or unavailable, the page is still reported
with a warning and the rest of the document still extracts.

Structure (Phase 2 Step 6)
--------------------------
Three additions, in decreasing order of reliability:

1. **Document metadata** — title, author and creation date from the PDF
   trailer, plus a declared effective date when the text states one.
2. **Outline (bookmark) sections** — when a PDF has an outline, each
   destination page is labelled with its bookmark. This is authored structure,
   not inference, so it is trusted over any heuristic.
3. **Heading heuristics** — only where there is no outline. Short lines that
   are numbered (`4.2 Service Charges`) or fully capitalised are treated as
   section headings and split the page into sub-segments.

What is deliberately *not* claimed: pypdf exposes a text layer, not table
structure. There is no table reconstruction here, and no attempt to guess which
column a value belongs to. What the extractor does instead is **make the column
boundary explicit**: a line whose fields are separated by a run of spaces is
rewritten with ` | ` separators, so `Savings      500      1,000` becomes
`Savings | 500 | 1,000`.

The separator matters because the raw spacing does not survive — `normalize_text`
collapses whitespace runs during chunking, so a column gap kept as spaces would
be gone by the time a chunk is embedded. Rewriting it to a visible delimiter is
what makes the structure reach the index, and it matches how HTML tables are
rendered, so both sources read the same way downstream.

A dedicated layout parser would be needed for true cell extraction with column
headers; that is out of Phase 2 scope and is not pretended here.

Hashing is deliberately *not* done here. Change detection and vector reuse key
off `Chunk.content_hash`, computed after normalisation and chunking — see
`chunking.py` and `IngestionPipeline`. A second hash at segment level would be
a parallel mechanism that nothing reads, and the dangerous kind of dead code:
one that looks authoritative.

Footnotes and conditions are never filtered. Step 6 is explicit that waiver
clauses, footnote markers and asterisked conditions must survive — in a fee
schedule, "*waived for senior citizens" is frequently the whole answer. Short
lines, lines beginning with `*` or `#`, and superscript-marked lines are
therefore kept verbatim, even though dropping them would produce tidier text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.logging import get_logger
from app.services.ingestion.base import (
    ExtractionResult,
    ExtractionStatus,
    ExtractionWarning,
    Extractor,
    TextSegment,
    WarningCode,
)
from app.services.ingestion.normalization import find_effective_date
from app.services.ingestion.ocr import OCRProvider

logger = get_logger(__name__)

# Below this many characters a page is treated as having no real text. A scanned
# page often yields a few stray glyphs from a header stamp.
_MIN_PAGE_CHARS = 8

# A heading is short. Anything longer is a sentence that happens to lack a
# full stop.
_MAX_HEADING_CHARS = 90

# "4.2", "4.2.1", "A.", "(iv)" — authored numbering is the strongest textual
# signal of a heading that survives into a plain text layer.
_NUMBERED_HEADING = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?|[A-Z]\.|\([ivxlcIVXLC]+\)|[IVXLC]+\.)\s+\S"
)

# Two or more consecutive spaces between non-space runs: the fingerprint of a
# text-layer table row.
_TABULAR_LINE = re.compile(r"\S {2,}\S")

# The gap itself, for rewriting into an explicit separator.
_COLUMN_GAP = re.compile(r" {2,}")

#: What a preserved column boundary looks like in extracted text.
COLUMN_SEPARATOR = " | "

#: Fallback page cap for callers that construct an extractor directly. The
#: configured value (`Settings.pdf_max_pages`) is what the running system uses;
#: see the note there for why a byte cap alone does not bound parsing work.
DEFAULT_MAX_PAGES = 2000

_SENTENCE_TAIL = (".", ",", ";", "?", "!")

#: Footnote and condition markers that must never be stripped.
_FOOTNOTE_PREFIXES = ("*", "†", "‡", "#", "^", "¹", "²", "³", "(a)", "(b)", "(c)", "Note")


@dataclass(frozen=True, slots=True)
class _Section:
    title: str | None
    lines: list[str]


class PDFExtractor(Extractor):
    extensions = frozenset({".pdf"})

    def __init__(
        self, ocr: OCRProvider | None = None, *, max_pages: int = DEFAULT_MAX_PAGES
    ) -> None:
        self._ocr = ocr
        self._max_pages = max_pages

    def extract(self, path: Path, *, original_filename: str) -> ExtractionResult:
        try:
            from pypdf import PdfReader
            from pypdf.errors import PdfReadError
        except ImportError:
            return self._unavailable(
                original_filename,
                "PDF support is not installed (pypdf missing).",
                (ExtractionWarning(WarningCode.MISSING_BINARY, "pypdf is not installed."),),
            )

        try:
            reader = PdfReader(str(path))
        except PdfReadError as exc:
            return self._failed(original_filename, f"PDF could not be parsed: {exc}")
        except Exception as exc:
            return self._failed(original_filename, f"PDF could not be opened: {type(exc).__name__}")

        if reader.is_encrypted:
            # An empty-password decrypt covers PDFs that are "encrypted" only to
            # set permissions, which is common for published rate cards.
            try:
                if reader.decrypt("") == 0:
                    return self._unavailable(
                        original_filename,
                        "PDF is password-protected and cannot be read.",
                    )
            except Exception:
                return self._unavailable(
                    original_filename, "PDF is password-protected and cannot be read."
                )

        doc_info = self._document_metadata(reader)
        outline = self._outline_sections(reader)

        segments: list[TextSegment] = []
        warnings: list[ExtractionWarning] = []
        scanned_pages = 0
        ocr_pages = 0
        tabular_lines = 0

        # Bound the work before entering the loop. `len(reader.pages)` is read
        # from the page tree, so it is known without parsing any content.
        total_pages = len(reader.pages)
        pages_to_read = min(total_pages, self._max_pages)
        truncated = pages_to_read < total_pages
        if truncated:
            # Loud, not silent: an operator must be able to tell a truncated
            # document from a short one, and an answer built on a truncated
            # document must be traceable to that fact.
            warnings.append(
                ExtractionWarning(
                    WarningCode.TRUNCATED,
                    f"PDF declares {total_pages} pages; only the first "
                    f"{pages_to_read} were extracted. Raise "
                    f"AURA_PDF_MAX_PAGES to index the rest.",
                )
            )
            logger.warning(
                "pdf_page_limit_exceeded",
                declared_pages=total_pages,
                extracted_pages=pages_to_read,
                limit=self._max_pages,
            )

        for index, page in enumerate(reader.pages[:pages_to_read], start=1):
            try:
                raw = page.extract_text() or ""
            except Exception as exc:
                # One bad page must not lose the other 39.
                warnings.append(
                    ExtractionWarning(
                        WarningCode.PARTIAL_EXTRACTION,
                        f"Page {index} could not be read: {type(exc).__name__}",
                        page_number=index,
                    )
                )
                continue

            text = raw.strip()

            if len(text) < _MIN_PAGE_CHARS:
                ocr_text = self._try_ocr(path, index, warnings)
                if ocr_text:
                    segments.append(
                        TextSegment(
                            text=ocr_text,
                            page_number=index,
                            section_title=outline.get(index),
                            metadata={
                                "extraction_method": "ocr",
                            },
                        )
                    )
                    ocr_pages += 1
                    continue

                scanned_pages += 1
                warnings.append(
                    ExtractionWarning(
                        WarningCode.SCANNED_PAGE_NO_TEXT if text else WarningCode.EMPTY_PAGE,
                        f"Page {index} contains no extractable text "
                        "(likely a scan or a blank page).",
                        page_number=index,
                    )
                )
                continue

            page_sections, page_tabular = self._split_page(
                text, outline_title=outline.get(index), has_outline=bool(outline)
            )
            tabular_lines += page_tabular

            for section in page_sections:
                body = "\n".join(section.lines).strip()
                if not body:
                    continue
                segments.append(
                    TextSegment(
                        text=body,
                        page_number=index,
                        section_title=section.title,
                        metadata={
                            "extraction_method": "text_layer",
                            # Tested on the separator, not on spacing: by this
                            # point `_preserve_columns` has already rewritten
                            # every column gap it found.
                            "content_kind": ("table" if COLUMN_SEPARATOR in body else "prose"),
                        },
                    )
                )

        metadata: dict[str, Any] = {
            # The declared count, even when truncated — a citation that says
            # "page 7 of 40000" should not be able to claim the document was
            # 2000 pages long.
            "page_count": total_pages,
            "pages_extracted": pages_to_read,
            "pages_truncated": truncated,
            "pages_with_text": len({s.page_number for s in segments if s.page_number}),
            "pages_without_text": scanned_pages,
            "pages_ocr_recovered": ocr_pages,
            "section_count": len(segments),
            "tabular_lines": tabular_lines,
            "has_outline": bool(outline),
            "extraction_method": "pdf",
            **doc_info,
        }

        if not segments:
            # Readable file, no text anywhere. EMPTY, not FAILED — the
            # distinction tells an operator whether to enable OCR or
            # investigate the file.
            return ExtractionResult(
                status=ExtractionStatus.EMPTY,
                source_filename=original_filename,
                warnings=tuple(warnings),
                metadata=metadata,
                error_message=(
                    "No extractable text. The PDF appears to be a scan; enable OCR to index it."
                ),
            )

        effective = find_effective_date("\n".join(s.text for s in segments))
        if effective is not None:
            metadata["effective_date"] = effective.isoformat()

        logger.info(
            "pdf_extracted",
            pages=pages_to_read,
            declared_pages=total_pages,
            sections=len(segments),
            pages_ocr=ocr_pages,
            tabular_lines=tabular_lines,
        )
        return ExtractionResult(
            status=ExtractionStatus.COMPLETED,
            source_filename=original_filename,
            segments=tuple(segments),
            warnings=tuple(warnings),
            metadata=metadata,
        )

    # -- structure -------------------------------------------------------

    @staticmethod
    def _document_metadata(reader: Any) -> dict[str, Any]:
        """Title/author/dates from the PDF trailer, defensively.

        `reader.metadata` reaches into arbitrary document-supplied objects and
        raises on malformed values often enough that each field is read
        independently — a broken author string must not cost us the title.
        """
        info: dict[str, Any] = {
            "pdf_title": None,
            "pdf_author": None,
            "pdf_subject": None,
            "pdf_created": None,
        }
        try:
            raw = reader.metadata
        except Exception:
            return info
        if raw is None:
            return info

        for key, attribute in (
            ("pdf_title", "title"),
            ("pdf_author", "author"),
            ("pdf_subject", "subject"),
        ):
            try:
                value = getattr(raw, attribute, None)
                if isinstance(value, str) and value.strip():
                    info[key] = value.strip()[:512]
            except Exception as exc:
                # A malformed field is the document's problem, not ours, and it
                # must not cost us the fields that did parse. Logged at debug:
                # at info level a corpus of imperfect PDFs would drown the log.
                logger.debug("pdf_metadata_field_unreadable", field=key, error=type(exc).__name__)
                continue

        try:
            created = raw.creation_date
            if created is not None:
                info["pdf_created"] = created.isoformat()
        except Exception as exc:
            # pypdf raises on out-of-spec date strings, which are common.
            logger.debug("pdf_creation_date_unreadable", error=type(exc).__name__)
        return info

    @staticmethod
    def _outline_sections(reader: Any) -> dict[int, str]:
        """Map 1-indexed page numbers to their bookmark title.

        Authored structure beats inference, so where an outline exists the
        heading heuristics are switched off entirely.
        """
        sections: dict[int, str] = {}

        def walk(entries: Any, depth: int = 0) -> None:
            if depth > 8:  # malformed PDFs can contain cyclic outlines
                return
            for entry in entries:
                if isinstance(entry, list):
                    walk(entry, depth + 1)
                    continue
                try:
                    title = str(entry.title).strip()
                    page_index = reader.get_destination_page_number(entry)
                except Exception as exc:
                    # A dangling destination is common in generated PDFs. Skip
                    # that bookmark; the rest of the outline is still usable.
                    logger.debug("pdf_outline_entry_unreadable", error=type(exc).__name__)
                    continue
                if not title or page_index is None:
                    continue
                # First bookmark on a page wins; later ones are subsections.
                sections.setdefault(int(page_index) + 1, title[:512])

        try:
            walk(reader.outline)
        except Exception:
            return {}
        return sections

    @classmethod
    def _split_page(
        cls, text: str, *, outline_title: str | None, has_outline: bool
    ) -> tuple[list[_Section], int]:
        """Split one page's text into heading-led sections.

        Returns the sections and how many lines looked tabular. Lines are kept
        verbatim — including their internal column spacing and any footnote
        markers — so nothing a reader would consider a condition is lost.
        """
        raw_lines = [line.rstrip() for line in text.splitlines()]
        tabular = sum(1 for line in raw_lines if _TABULAR_LINE.search(line))

        # Heading detection runs on the raw line (column gaps are one of the
        # signals that a line is *not* a heading); the rewrite happens after.
        kept = [(line, cls._is_heading(line.strip())) for line in raw_lines if line.strip()]

        if has_outline:
            # Trust the document's own structure; do not second-guess it.
            return [
                _Section(
                    title=outline_title,
                    lines=[cls._preserve_columns(line) for line, _ in kept],
                )
            ], tabular

        sections: list[_Section] = []
        current = _Section(title=outline_title, lines=[])

        for line, is_heading in kept:
            if is_heading:
                if current.lines:
                    sections.append(current)
                current = _Section(title=line.strip()[:512], lines=[])
                continue
            current.lines.append(cls._preserve_columns(line))

        if current.lines:
            sections.append(current)
        if sections:
            return sections, tabular
        return [_Section(outline_title, [cls._preserve_columns(line) for line, _ in kept])], tabular

    @staticmethod
    def _preserve_columns(line: str) -> str:
        """Turn a run-of-spaces column gap into an explicit ` | ` separator.

        Only applied to lines that actually look tabular, so ordinary prose
        with a stray double space is left alone.
        """
        if not _TABULAR_LINE.search(line):
            return line
        return _COLUMN_GAP.sub(COLUMN_SEPARATOR, line.strip())

    @staticmethod
    def _is_heading(line: str) -> bool:
        """Heuristic heading test, biased towards false negatives.

        Mislabelling a heading as body text costs a section title. Mislabelling
        body text as a heading splits a sentence away from its context, which is
        worse — so every rule here demands a positive signal.
        """
        if len(line) > _MAX_HEADING_CHARS or len(line) < 3:
            return False
        if line.endswith(_SENTENCE_TAIL):
            return False
        if line.startswith(_FOOTNOTE_PREFIXES):
            # A footnote is content, never a heading.
            return False
        if _TABULAR_LINE.search(line):
            # A table row, not a heading.
            return False
        letters = [c for c in line if c.isalpha()]
        if len(letters) < 3:
            return False

        if _NUMBERED_HEADING.match(line):
            return True
        # Fully capitalised, e.g. "SCHEDULE OF CHARGES".
        return all(c.isupper() for c in letters) and len(letters) >= 4

    def _try_ocr(
        self, path: Path, page_number: int, warnings: list[ExtractionWarning]
    ) -> str | None:
        """Attempt OCR for one page. Returns None when unavailable or unusable."""
        if self._ocr is None or not self._ocr.is_available:
            return None

        try:
            return self._ocr.extract_pdf_page(path, page_number)
        except Exception as exc:
            warnings.append(
                ExtractionWarning(
                    WarningCode.OCR_FAILED,
                    f"OCR failed for page {page_number}: {type(exc).__name__}",
                    page_number=page_number,
                )
            )
            return None
