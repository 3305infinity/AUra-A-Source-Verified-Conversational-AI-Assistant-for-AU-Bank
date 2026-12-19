"""Extractor registry: maps a file extension to its extractor.

Built per-settings rather than as a module global, so a test can construct a
registry with a mock OCR or ASR provider without patching imports.
"""

from __future__ import annotations

from pathlib import Path

from app.core.config import Settings
from app.services.ingestion.base import Extractor
from app.services.ingestion.extractors.audio import AudioExtractor
from app.services.ingestion.extractors.csv_table import CSVExtractor
from app.services.ingestion.extractors.html_document import HTMLDocumentExtractor
from app.services.ingestion.extractors.image import ImageExtractor
from app.services.ingestion.extractors.pdf import PDFExtractor
from app.services.ingestion.extractors.text import TextExtractor
from app.services.ingestion.extractors.video import VideoExtractor
from app.services.ingestion.ocr import OCRProvider, build_ocr_provider
from app.services.ingestion.transcription.base import TranscriptionProvider
from app.services.ingestion.transcription.registry import build_transcription_provider


class ExtractorRegistry:
    """Resolves an extractor by file extension."""

    def __init__(self, extractors: list[Extractor]) -> None:
        self._by_extension: dict[str, Extractor] = {}
        for extractor in extractors:
            for extension in extractor.extensions:
                self._by_extension[extension.lower()] = extractor

    def get(self, filename: str | Path) -> Extractor | None:
        extension = Path(str(filename)).suffix.lower()
        return self._by_extension.get(extension)

    @property
    def supported_extensions(self) -> frozenset[str]:
        return frozenset(self._by_extension)


def build_registry(
    settings: Settings,
    *,
    ocr: OCRProvider | None = None,
    transcription: TranscriptionProvider | None = None,
) -> ExtractorRegistry:
    """Construct a registry from settings, allowing provider injection."""
    ocr_provider = ocr if ocr is not None else build_ocr_provider(settings)
    asr_provider = (
        transcription if transcription is not None else build_transcription_provider(settings)
    )

    return ExtractorRegistry(
        [
            PDFExtractor(ocr_provider, max_pages=settings.pdf_max_pages),
            TextExtractor(),
            CSVExtractor(),
            HTMLDocumentExtractor(),
            ImageExtractor(ocr_provider),
            AudioExtractor(asr_provider, settings),
            VideoExtractor(asr_provider, settings),
        ]
    )
