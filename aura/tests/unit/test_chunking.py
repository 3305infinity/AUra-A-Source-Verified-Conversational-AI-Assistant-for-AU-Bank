"""Chunking tests: determinism, provenance preservation and boundary cases."""

from __future__ import annotations

import pytest

from app.services.ingestion.base import (
    ExtractionResult,
    ExtractionStatus,
    TextSegment,
)
from app.services.ingestion.chunking import (
    ChunkingConfig,
    chunk_extraction,
    chunk_segment,
)


def _result(*segments: TextSegment) -> ExtractionResult:
    return ExtractionResult(
        status=ExtractionStatus.COMPLETED, source_filename="t.txt", segments=segments
    )


class TestDeterminism:
    def test_same_input_produces_identical_chunks(self):
        segment = TextSegment(text="Sentence one. Sentence two. " * 200)
        config = ChunkingConfig(chunk_size=300, chunk_overlap=50)

        first = chunk_segment(segment, config, 0)
        second = chunk_segment(segment, config, 0)

        assert [c.content for c in first] == [c.content for c in second]
        assert [c.index for c in first] == [c.index for c in second]

    def test_repeated_runs_are_stable_across_many_iterations(self):
        segment = TextSegment(text="भारत में बैंकिंग। " * 150)
        config = ChunkingConfig(chunk_size=200, chunk_overlap=40)
        baseline = [c.content for c in chunk_segment(segment, config, 0)]
        for _ in range(5):
            assert [c.content for c in chunk_segment(segment, config, 0)] == baseline


class TestProvenancePreservation:
    def test_page_number_is_carried_onto_every_chunk(self):
        segment = TextSegment(text="word " * 500, page_number=7)
        chunks = chunk_segment(segment, ChunkingConfig(chunk_size=200), 0)
        assert len(chunks) > 1
        assert all(c.page_number == 7 for c in chunks)

    def test_timestamps_are_carried_onto_every_chunk(self):
        segment = TextSegment(
            text="spoken words " * 200, start_time_seconds=12.5, end_time_seconds=48.0
        )
        chunks = chunk_segment(segment, ChunkingConfig(chunk_size=150, chunk_overlap=20), 0)
        assert len(chunks) > 1
        assert all(c.start_time_seconds == 12.5 for c in chunks)
        assert all(c.end_time_seconds == 48.0 for c in chunks)

    def test_section_title_is_preserved(self):
        segment = TextSegment(text="x " * 400, section_title="Rows 2-26")
        chunks = chunk_segment(segment, ChunkingConfig(chunk_size=200), 0)
        assert all(c.section_title == "Rows 2-26" for c in chunks)

    def test_segment_metadata_is_merged_into_chunk_metadata(self):
        segment = TextSegment(text="content " * 200, metadata={"extraction_method": "ocr"})
        chunks = chunk_segment(segment, ChunkingConfig(chunk_size=200), 0)
        assert all(c.metadata["extraction_method"] == "ocr" for c in chunks)

    def test_pages_are_never_merged_into_one_chunk(self):
        """Two short pages must not share a chunk — a merged chunk cannot cite."""
        result = _result(
            TextSegment(text="Short page one.", page_number=1),
            TextSegment(text="Short page two.", page_number=2),
        )
        chunks = chunk_extraction(result, ChunkingConfig(chunk_size=5000))
        assert len(chunks) == 2
        assert chunks[0].page_number == 1
        assert chunks[1].page_number == 2


class TestChunkSizing:
    def test_chunks_respect_the_size_limit(self):
        segment = TextSegment(text="word " * 2000)
        config = ChunkingConfig(chunk_size=500, chunk_overlap=0)
        for chunk in chunk_segment(segment, config, 0):
            assert len(chunk.content) <= 500

    def test_overlap_repeats_the_previous_tail(self):
        segment = TextSegment(text="A" * 300 + " " + "B" * 300)
        config = ChunkingConfig(chunk_size=320, chunk_overlap=50, min_chunk_chars=1)
        chunks = chunk_segment(segment, config, 0)
        assert len(chunks) >= 2
        assert len(chunks[1].content) > 300

    def test_indices_are_contiguous_across_segments(self):
        result = _result(
            TextSegment(text="alpha " * 200, page_number=1),
            TextSegment(text="beta " * 200, page_number=2),
        )
        chunks = chunk_extraction(result, ChunkingConfig(chunk_size=200))
        assert [c.index for c in chunks] == list(range(len(chunks)))


class TestBoundaryCases:
    def test_empty_segment_produces_no_chunks(self):
        assert chunk_segment(TextSegment(text=""), ChunkingConfig(), 0) == []

    def test_whitespace_only_segment_produces_no_chunks(self):
        assert chunk_segment(TextSegment(text="   \n\n  "), ChunkingConfig(), 0) == []

    def test_extraction_with_no_segments_produces_no_chunks(self):
        assert chunk_extraction(_result()) == []

    def test_text_shorter_than_minimum_still_produces_one_chunk(self):
        """A short document must not vanish."""
        chunks = chunk_segment(TextSegment(text="Tiny."), ChunkingConfig(min_chunk_chars=100), 0)
        assert len(chunks) == 1
        assert chunks[0].content == "Tiny."

    def test_single_very_long_word_is_split(self):
        """No separator exists; the character fallback must still terminate."""
        chunks = chunk_segment(
            TextSegment(text="A" * 5000), ChunkingConfig(chunk_size=500, chunk_overlap=0), 0
        )
        assert len(chunks) >= 10
        assert all(len(c.content) <= 500 for c in chunks)

    def test_very_long_document_terminates(self):
        chunks = chunk_segment(
            TextSegment(text="sentence. " * 20000),
            ChunkingConfig(chunk_size=1000, chunk_overlap=100),
            0,
        )
        assert len(chunks) > 100

    def test_devanagari_danda_is_a_break_candidate(self):
        """Hindi sentence boundaries must be usable split points."""
        text = "पहला वाक्य। " * 100
        chunks = chunk_segment(
            TextSegment(text=text), ChunkingConfig(chunk_size=200, chunk_overlap=0), 0
        )
        assert len(chunks) > 1
        assert all(len(c.content) <= 200 for c in chunks)

    def test_exact_chunk_size_is_not_split(self):
        text = "A" * 500
        chunks = chunk_segment(
            TextSegment(text=text), ChunkingConfig(chunk_size=500, chunk_overlap=0), 0
        )
        assert len(chunks) == 1


class TestConfigValidation:
    def test_overlap_equal_to_size_is_rejected(self):
        with pytest.raises(ValueError, match="chunk_overlap"):
            ChunkingConfig(chunk_size=100, chunk_overlap=100)

    def test_negative_overlap_is_rejected(self):
        with pytest.raises(ValueError, match="chunk_overlap"):
            ChunkingConfig(chunk_size=100, chunk_overlap=-1)

    def test_zero_chunk_size_is_rejected(self):
        with pytest.raises(ValueError, match="chunk_size"):
            ChunkingConfig(chunk_size=0)
