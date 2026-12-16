"""PDF structure: headings, document metadata, tabular lines and footnotes.

The fixture is a synthetic fee schedule with invented figures. These tests
check what Step 6 actually asks for — that banking conditions and waiver
clauses survive extraction, and that column alignment is not destroyed.

What is deliberately *not* asserted anywhere here is table cell parsing. pypdf
exposes a text layer, not table structure, and the extractor claims only to
preserve column whitespace. Testing for cells would be testing a capability
that does not exist.
"""

from __future__ import annotations

from app.services.ingestion.base import ExtractionStatus
from app.services.ingestion.extractors.pdf import PDFExtractor
from app.services.ingestion.ocr import DisabledOCRProvider


def _extract(path):
    return PDFExtractor(DisabledOCRProvider()).extract(path, original_filename=path.name)


class TestDocumentMetadata:
    def test_the_pdf_title_is_read_from_the_trailer(self, structured_pdf):
        result = _extract(structured_pdf)
        assert result.metadata["pdf_title"] == "Synthetic Schedule of Charges"

    def test_the_author_is_read(self, structured_pdf):
        assert _extract(structured_pdf).metadata["pdf_author"] == "AUra Test Fixture"

    def test_missing_metadata_does_not_break_extraction(self, synthetic_pdf):
        """A PDF with no /Info is ordinary, not an error."""
        result = _extract(synthetic_pdf)
        assert result.status is ExtractionStatus.COMPLETED
        assert result.metadata["pdf_title"] is None

    def test_a_declared_effective_date_is_captured(self, structured_pdf):
        assert _extract(structured_pdf).metadata["effective_date"] == "2026-04-01"


class TestHeadings:
    def test_a_numbered_heading_starts_a_new_section(self, structured_pdf):
        result = _extract(structured_pdf)
        titles = [s.section_title for s in result.segments]
        assert "1. Savings Account" in titles
        assert "2. Debit Cards" in titles

    def test_an_all_caps_heading_is_recognised(self, structured_pdf):
        titles = [s.section_title for s in _extract(structured_pdf).segments]
        assert "SCHEDULE OF CHARGES" in titles

    def test_content_stays_with_its_heading(self, structured_pdf):
        result = _extract(structured_pdf)
        debit = next(s for s in result.segments if "classic debit card" in s.text)
        assert debit.section_title == "2. Debit Cards"

    def test_every_segment_keeps_its_page_number(self, structured_pdf):
        result = _extract(structured_pdf)
        assert all(s.page_number == 1 for s in result.segments)

    def test_extraction_does_not_emit_a_second_content_hash(self, structured_pdf):
        """One hashing mechanism, not two.

        Change detection and vector reuse key off `Chunk.content_hash`. A
        segment-level hash would be shadowed by it in chunk metadata and read
        by nothing — dead code that still looks authoritative.
        """
        result = _extract(structured_pdf)
        assert all("content_hash" not in s.metadata for s in result.segments)


class TestConditionsArePreserved:
    def test_a_footnote_waiver_clause_survives(self, structured_pdf):
        """ "*All charges are exclusive of taxes" is frequently the whole answer."""
        assert "exclusive of applicable taxes" in _extract(structured_pdf).text

    def test_a_footnote_line_is_not_mistaken_for_a_heading(self, structured_pdf):
        result = _extract(structured_pdf)
        titles = [s.section_title for s in result.segments]
        assert not any(title and title.startswith("*") for title in titles)

    def test_per_row_waiver_conditions_survive(self, structured_pdf):
        text = _extract(structured_pdf).text
        assert "Senior citizens" in text
        assert "First book free" in text


class TestTabularLines:
    def test_column_boundaries_become_explicit_separators(self, structured_pdf):
        """Raw spacing would be collapsed by normalisation before chunking.

        `Duplicate statement 100 Senior citizens` reads as one run of words.
        A visible delimiter is what actually reaches the index.
        """
        result = _extract(structured_pdf)
        row = next(s for s in result.segments if "Duplicate statement" in s.text)
        line = next(ln for ln in row.text.splitlines() if "Duplicate statement" in ln)
        assert line == "Duplicate statement | 100 | Senior citizens"

    def test_the_separator_survives_normalisation(self, structured_pdf):
        """The property that matters: the boundary is still there after chunking."""
        from app.services.ingestion.normalization import normalize_text

        result = _extract(structured_pdf)
        row = next(s for s in result.segments if "Duplicate statement" in s.text)
        assert "Duplicate statement | 100" in normalize_text(row.text)

    def test_ordinary_prose_is_not_rewritten(self, structured_pdf):
        result = _extract(structured_pdf)
        debit = next(s for s in result.segments if "classic debit card" in s.text)
        assert "|" not in debit.text

    def test_tabular_lines_are_counted(self, structured_pdf):
        assert _extract(structured_pdf).metadata["tabular_lines"] >= 2

    def test_a_tabular_section_is_labelled_as_a_table(self, structured_pdf):
        result = _extract(structured_pdf)
        row = next(s for s in result.segments if "Duplicate statement" in s.text)
        assert row.metadata["content_kind"] == "table"

    def test_a_table_row_is_never_treated_as_a_heading(self, structured_pdf):
        titles = [s.section_title for s in _extract(structured_pdf).segments]
        assert not any(title and "Duplicate statement" in title for title in titles)


class TestExistingBehaviourIsUnchanged:
    def test_page_numbers_and_counts_still_work(self, synthetic_pdf):
        result = _extract(synthetic_pdf)
        assert result.status is ExtractionStatus.COMPLETED
        assert result.metadata["page_count"] == 1
        assert result.metadata["pages_with_text"] == 1
        assert "AUra synthetic PDF" in result.text

    def test_a_corrupt_pdf_still_reports_failed(self, tmp_path):
        path = tmp_path / "corrupt.pdf"
        path.write_bytes(b"%PDF-1.4\nthis is not a real pdf body")
        result = _extract(path)
        assert result.status is ExtractionStatus.FAILED
