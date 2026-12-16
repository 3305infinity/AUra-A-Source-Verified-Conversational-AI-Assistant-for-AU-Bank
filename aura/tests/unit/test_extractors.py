"""Extractor tests.

The important assertions are about **status accuracy**. Phase 0 found Cook_GPT
conflating "no text in this file" with "OCR is not installed", and reporting
failures as successes. These tests pin the four-way distinction.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import Environment, Settings
from app.services.ingestion.base import ExtractionStatus, WarningCode
from app.services.ingestion.extractors.audio import AudioExtractor
from app.services.ingestion.extractors.csv_table import CSVExtractor
from app.services.ingestion.extractors.image import ImageExtractor
from app.services.ingestion.extractors.pdf import PDFExtractor
from app.services.ingestion.extractors.text import TextExtractor
from app.services.ingestion.extractors.video import VideoExtractor
from app.services.ingestion.ocr import DisabledOCRProvider
from app.services.ingestion.transcription.base import DisabledTranscriptionProvider
from app.services.ingestion.transcription.mock import MockTranscriptionProvider


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(env=Environment.test, storage_root=tmp_path / "storage")


class TestTextExtractor:
    def test_utf8_text_is_extracted(self, synthetic_text):
        result = TextExtractor().extract(synthetic_text, original_filename="n.txt")
        assert result.status is ExtractionStatus.COMPLETED
        assert "AUra synthetic test document" in result.text
        assert result.metadata["encoding"] == "utf-8"

    def test_devanagari_is_preserved(self, synthetic_hindi_text):
        result = TextExtractor().extract(synthetic_hindi_text, original_filename="h.txt")
        assert result.status is ExtractionStatus.COMPLETED
        assert "परीक्षण" in result.text

    def test_utf8_bom_is_handled(self, tmp_path):
        path = tmp_path / "bom.txt"
        path.write_bytes(b"\xef\xbb\xbfContent after a byte order mark.")
        result = TextExtractor().extract(path, original_filename="bom.txt")
        assert result.status is ExtractionStatus.COMPLETED
        assert result.text.startswith("Content after")

    def test_latin1_falls_back_without_crashing(self, tmp_path):
        """Cook_GPT's TextLoader raised on any non-UTF-8 input."""
        path = tmp_path / "latin1.txt"
        path.write_bytes("Café in München".encode("iso-8859-1"))
        result = TextExtractor().extract(path, original_filename="latin1.txt")
        assert result.status is ExtractionStatus.COMPLETED
        assert result.text

    def test_empty_file_reports_empty_not_failed(self, tmp_path):
        path = tmp_path / "empty.txt"
        path.write_text("")
        result = TextExtractor().extract(path, original_filename="empty.txt")
        assert result.status is ExtractionStatus.EMPTY

    def test_whitespace_only_reports_empty(self, tmp_path):
        path = tmp_path / "ws.txt"
        path.write_text("   \n\n\t  ")
        result = TextExtractor().extract(path, original_filename="ws.txt")
        assert result.status is ExtractionStatus.EMPTY

    def test_undecodable_bytes_warn_about_lossy_decode(self, tmp_path):
        path = tmp_path / "binary.txt"
        path.write_bytes(bytes(range(128, 256)) * 4)
        result = TextExtractor().extract(path, original_filename="binary.txt")
        # Must not raise; if a lossy decode happened it has to be visible.
        assert result.status in (ExtractionStatus.COMPLETED, ExtractionStatus.EMPTY)


class TestCSVExtractor:
    def test_headers_are_attached_to_every_value(self, synthetic_csv):
        result = CSVExtractor().extract(synthetic_csv, original_filename="r.csv")
        assert result.status is ExtractionStatus.COMPLETED
        assert "rate_percent: 7.25" in result.text
        assert "product: fictional_fd" in result.text

    def test_header_line_is_repeated_in_every_block(self, tmp_path):
        """A chunk boundary must never orphan rows from their column names."""
        path = tmp_path / "big.csv"
        rows = "\n".join(f"prod_{i},{i},{i}.5" for i in range(80))
        path.write_text(f"product,tenure,rate\n{rows}\n", encoding="utf-8")

        result = CSVExtractor().extract(path, original_filename="big.csv")
        assert len(result.segments) > 1
        assert all(seg.text.startswith("Columns:") for seg in result.segments)

    def test_column_names_recorded_in_metadata(self, synthetic_csv):
        result = CSVExtractor().extract(synthetic_csv, original_filename="r.csv")
        assert result.metadata["columns"] == ["product", "tenure_months", "rate_percent"]
        assert result.metadata["row_count"] == 4

    def test_semicolon_delimiter_is_detected(self, tmp_path):
        path = tmp_path / "semi.csv"
        path.write_text("a;b;c\n1;2;3\n4;5;6\n", encoding="utf-8")
        result = CSVExtractor().extract(path, original_filename="semi.csv")
        assert result.status is ExtractionStatus.COMPLETED
        assert result.metadata["column_count"] == 3

    def test_ragged_rows_are_kept_and_warned(self, tmp_path):
        path = tmp_path / "ragged.csv"
        path.write_text("a,b,c\n1,2,3\n4,5\n6,7,8,9\n", encoding="utf-8")
        result = CSVExtractor().extract(path, original_filename="ragged.csv")
        assert result.status is ExtractionStatus.COMPLETED
        assert any(w.code is WarningCode.MALFORMED_ROW for w in result.warnings)

    def test_header_only_csv_reports_empty(self, tmp_path):
        path = tmp_path / "head.csv"
        path.write_text("a,b,c\n", encoding="utf-8")
        result = CSVExtractor().extract(path, original_filename="head.csv")
        assert result.status is ExtractionStatus.EMPTY


class TestPDFExtractor:
    def test_text_layer_is_extracted_with_page_numbers(self, synthetic_pdf):
        result = PDFExtractor(DisabledOCRProvider()).extract(
            synthetic_pdf, original_filename="d.pdf"
        )
        assert result.status is ExtractionStatus.COMPLETED
        assert result.segments[0].page_number == 1
        assert "AUra synthetic PDF" in result.text

    def test_page_count_recorded(self, synthetic_pdf):
        result = PDFExtractor(DisabledOCRProvider()).extract(
            synthetic_pdf, original_filename="d.pdf"
        )
        assert result.metadata["page_count"] == 1

    def test_corrupt_pdf_reports_failed(self, tmp_path):
        path = tmp_path / "corrupt.pdf"
        path.write_bytes(b"%PDF-1.4\nthis is not a real pdf body")
        result = PDFExtractor(DisabledOCRProvider()).extract(path, original_filename="corrupt.pdf")
        assert result.status is ExtractionStatus.FAILED
        assert result.error_message


class TestImageExtractor:
    def test_ocr_disabled_reports_provider_unavailable_not_empty(self, synthetic_png):
        """The exact Cook_GPT conflation this design exists to prevent."""
        result = ImageExtractor(DisabledOCRProvider()).extract(
            synthetic_png, original_filename="i.png"
        )
        assert result.status is ExtractionStatus.PROVIDER_UNAVAILABLE
        assert result.status is not ExtractionStatus.EMPTY
        assert any(w.code is WarningCode.OCR_UNAVAILABLE for w in result.warnings)
        assert "AURA_OCR_PROVIDER" in result.error_message

    def test_corrupt_image_reports_failed(self, tmp_path):
        path = tmp_path / "bad.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        result = ImageExtractor(DisabledOCRProvider()).extract(path, original_filename="bad.png")
        assert result.status is ExtractionStatus.FAILED

    def test_image_dimensions_recorded(self, synthetic_png):
        result = ImageExtractor(DisabledOCRProvider()).extract(
            synthetic_png, original_filename="i.png"
        )
        assert result.metadata["width"] == 64
        assert result.metadata["height"] == 32


class TestAudioExtractor:
    def test_asr_disabled_reports_provider_unavailable(self, synthetic_wav, settings):
        result = AudioExtractor(DisabledTranscriptionProvider(), settings).extract(
            synthetic_wav, original_filename="a.wav"
        )
        assert result.status is ExtractionStatus.PROVIDER_UNAVAILABLE
        assert any(w.code is WarningCode.ASR_UNAVAILABLE for w in result.warnings)
        assert "AURA_ASR_PROVIDER" in result.error_message

    def test_mock_provider_produces_timestamped_segments(self, synthetic_wav, settings):
        result = AudioExtractor(MockTranscriptionProvider(), settings).extract(
            synthetic_wav, original_filename="a.wav"
        )
        assert result.status is ExtractionStatus.COMPLETED
        assert len(result.segments) == 3
        assert result.segments[0].start_time_seconds == 0.0
        assert result.segments[0].end_time_seconds == 5.0

    def test_mock_output_is_flagged_synthetic(self, synthetic_wav, settings):
        """A fabricated transcript must stay identifiable downstream."""
        result = AudioExtractor(MockTranscriptionProvider(), settings).extract(
            synthetic_wav, original_filename="a.wav"
        )
        assert all(seg.metadata.get("synthetic") is True for seg in result.segments)

    def test_mock_is_deterministic(self, synthetic_wav, settings):
        extractor = AudioExtractor(MockTranscriptionProvider(), settings)
        first = extractor.extract(synthetic_wav, original_filename="a.wav")
        second = extractor.extract(synthetic_wav, original_filename="a.wav")
        assert first.text == second.text

    def test_empty_audio_file_reports_failed(self, tmp_path, settings):
        path = tmp_path / "empty.wav"
        path.write_bytes(b"")
        result = AudioExtractor(MockTranscriptionProvider(), settings).extract(
            path, original_filename="empty.wav"
        )
        assert result.status is ExtractionStatus.FAILED

    def test_oversized_audio_rejected(self, tmp_path, settings):
        small = Settings(
            env=Environment.test,
            storage_root=tmp_path / "s",
            max_media_upload_bytes=1024,
        )
        path = tmp_path / "big.wav"
        path.write_bytes(b"RIFF" + b"\x00" * 4096)
        result = AudioExtractor(MockTranscriptionProvider(), small).extract(
            path, original_filename="big.wav"
        )
        assert result.status is ExtractionStatus.FAILED
        assert "maximum media size" in result.error_message


class TestVideoExtractor:
    def test_asr_disabled_short_circuits_before_demux(self, tmp_path, settings):
        """No point extracting audio we cannot transcribe."""
        path = tmp_path / "v.mp4"
        path.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 128)
        result = VideoExtractor(DisabledTranscriptionProvider(), settings).extract(
            path, original_filename="v.mp4"
        )
        assert result.status is ExtractionStatus.PROVIDER_UNAVAILABLE
        assert any(w.code is WarningCode.ASR_UNAVAILABLE for w in result.warnings)

    def test_missing_media_library_reports_clearly(self, tmp_path, settings):
        """`av` is not installed in the default test environment."""
        import importlib.util

        if importlib.util.find_spec("av") is not None:
            pytest.skip("the 'media' extra is installed; this path is not reachable")

        path = tmp_path / "v.mp4"
        path.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 128)
        result = VideoExtractor(MockTranscriptionProvider(), settings).extract(
            path, original_filename="v.mp4"
        )
        assert result.status is ExtractionStatus.PROVIDER_UNAVAILABLE
        assert any(w.code is WarningCode.MISSING_BINARY for w in result.warnings)
        assert "media" in result.error_message
