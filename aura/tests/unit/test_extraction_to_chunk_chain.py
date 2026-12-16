"""What survives the journey from extracted bytes to a stored chunk.

Two claims in the Checkpoint C design only hold if they hold *after* chunking,
which is where normalisation runs:

1. **Table column boundaries reach the index.** Asserting this at the extractor
   is not enough — `normalize_text` collapses whitespace during chunking, so a
   boundary kept as spaces would be gone before anything was embedded.
2. **There is exactly one content hash.** Change detection and vector reuse key
   off `Chunk.content_hash`. These tests pin that it is the chunk's own text
   that is hashed, and that it is stable across the whitespace differences two
   fetches of the same page produce.
"""

from __future__ import annotations

from app.services.ingestion.base import (
    ExtractionResult,
    ExtractionStatus,
    TextSegment,
)
from app.services.ingestion.chunking import ChunkingConfig, chunk_extraction
from app.services.ingestion.extractors.pdf import PDFExtractor
from app.services.ingestion.normalization import content_fingerprint
from app.services.ingestion.ocr import DisabledOCRProvider
from app.services.ingestion.web.html import extract_html

CONFIG = ChunkingConfig(chunk_size=400, chunk_overlap=40, min_chunk_chars=20)


def _chunks(result: ExtractionResult):
    return chunk_extraction(result, CONFIG)


class TestPDFTablesReachTheChunk:
    def test_the_column_separator_survives_chunking(self, structured_pdf):
        result = PDFExtractor(DisabledOCRProvider()).extract(
            structured_pdf, original_filename="charges.pdf"
        )
        text = "\n".join(c.content for c in _chunks(result))
        assert "Duplicate statement | 100 | Senior citizens" in text

    def test_the_waiver_clause_survives_chunking(self, structured_pdf):
        result = PDFExtractor(DisabledOCRProvider()).extract(
            structured_pdf, original_filename="charges.pdf"
        )
        text = "\n".join(c.content for c in _chunks(result))
        assert "exclusive of applicable taxes" in text

    def test_the_section_title_reaches_the_chunk(self, structured_pdf):
        result = PDFExtractor(DisabledOCRProvider()).extract(
            structured_pdf, original_filename="charges.pdf"
        )
        chunk = next(c for c in _chunks(result) if "classic debit card" in c.content)
        assert chunk.section_title == "2. Debit Cards"
        assert chunk.page_number == 1


class TestHTMLTablesReachTheChunk:
    def test_labelled_table_cells_survive_chunking(self):
        html = """
        <html><body><h2>Fixed Deposit Rates</h2><table>
          <tr><th>Tenure</th><th>General</th><th>Senior citizen</th></tr>
          <tr><td>12 months</td><td>7.25%</td><td>7.75%</td></tr>
        </table></body></html>
        """
        extraction = extract_html(html, source_url="https://www.example.com/fd")
        result = ExtractionResult(
            status=ExtractionStatus.COMPLETED,
            source_filename="fd.html",
            segments=extraction.segments,
        )
        text = "\n".join(c.content for c in _chunks(result))
        assert "Senior citizen: 7.75%" in text

    def test_the_untrusted_marker_reaches_the_chunk(self):
        html = "<html><body><p>The annual debit card fee is 199 rupees.</p></body></html>"
        extraction = extract_html(html, source_url="https://www.example.com/fees")
        result = ExtractionResult(
            status=ExtractionStatus.COMPLETED,
            source_filename="fees.html",
            segments=extraction.segments,
        )
        chunks = _chunks(result)
        assert chunks
        assert all(c.metadata["untrusted"] is True for c in chunks)


class TestTheSingleContentHash:
    def _one_chunk(self, text: str):
        result = ExtractionResult(
            status=ExtractionStatus.COMPLETED,
            source_filename="x.txt",
            segments=(TextSegment(text=text),),
        )
        chunks = _chunks(result)
        assert len(chunks) == 1
        return chunks[0]

    def test_the_hash_is_of_the_chunks_own_text(self):
        chunk = self._one_chunk("The annual debit card fee is 199 rupees per year.")
        assert chunk.content_hash == content_fingerprint(chunk.content)
        assert len(chunk.content_hash) == 64

    def test_reflowed_whitespace_does_not_change_the_hash(self):
        """Why change detection does not hash raw bytes.

        A server that reflows its HTML would otherwise mark every page as
        changed on every crawl and re-embed the whole corpus daily.
        """
        first = self._one_chunk("The annual debit card fee is 199 rupees per year.")
        second = self._one_chunk("The annual debit card fee is\n199   rupees per year.")
        assert first.content_hash == second.content_hash

    def test_a_changed_figure_does_change_the_hash(self):
        first = self._one_chunk("The annual debit card fee is 199 rupees per year.")
        second = self._one_chunk("The annual debit card fee is 299 rupees per year.")
        assert first.content_hash != second.content_hash

    def test_case_is_significant(self):
        """Product names and rate labels carry meaning in their case."""
        first = self._one_chunk("The Annual Debit Card Fee is 199 rupees per year.")
        second = self._one_chunk("the annual debit card fee is 199 rupees per year.")
        assert first.content_hash != second.content_hash

    def test_a_table_row_and_its_prose_form_hash_differently(self):
        """The separator is content, so the two are genuinely different chunks."""
        first = self._one_chunk("Duplicate statement | 100 | Senior citizens are exempt.")
        second = self._one_chunk("Duplicate statement 100 Senior citizens are exempt.")
        assert first.content_hash != second.content_hash

    def test_segment_metadata_never_shadows_the_chunk_hash(self):
        """A stray hash in segment metadata must not win over the real one."""
        result = ExtractionResult(
            status=ExtractionStatus.COMPLETED,
            source_filename="x.txt",
            segments=(
                TextSegment(
                    text="The annual debit card fee is 199 rupees per year.",
                    metadata={"content_hash": "0" * 64},
                ),
            ),
        )
        chunk = _chunks(result)[0]
        assert chunk.content_hash == content_fingerprint(chunk.content)
        assert chunk.content_hash != "0" * 64
