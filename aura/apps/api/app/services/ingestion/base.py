"""Extractor contract.

Every extractor returns an `ExtractionResult`, whatever the format and whatever
went wrong. The shape is uniform so the pipeline never needs to know which
extractor ran.

The status model is the important part. Phase 0 found two failure modes worth
designing against:

* Cook_GPT's OCR returned `""` when Tesseract was missing, so an image with no
  readable text and an image the server *could not read* were indistinguishable.
* `ingest_file` caught every exception and returned the string
  `"Processed file "` — a failure that reads like success.

So `ExtractionStatus` separates four outcomes that genuinely differ:

* `COMPLETED` — text was extracted.
* `EMPTY` — the file was readable and genuinely contains no text (a blank page).
* `PROVIDER_UNAVAILABLE` — a capability is switched off or a binary is missing.
  Nothing is wrong with the file; we simply cannot read it right now.
* `FAILED` — the file is corrupt or could not be parsed.

`EMPTY` and `PROVIDER_UNAVAILABLE` must never collapse into each other: the
first is a fact about the document, the second is a fact about the deployment.
"""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class ExtractionStatus(str, enum.Enum):
    COMPLETED = "completed"
    EMPTY = "empty"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    FAILED = "failed"


class WarningCode(str, enum.Enum):
    """Machine-readable warnings. Surfaced to operators, not swallowed."""

    SCANNED_PAGE_NO_TEXT = "scanned_page_no_text"
    EMPTY_PAGE = "empty_page"
    OCR_UNAVAILABLE = "ocr_unavailable"
    OCR_FAILED = "ocr_failed"
    ASR_UNAVAILABLE = "asr_unavailable"
    ASR_FAILED = "asr_failed"
    ENCODING_FALLBACK = "encoding_fallback"
    MALFORMED_ROW = "malformed_row"
    MISSING_BINARY = "missing_binary"
    UNSUPPORTED_CODEC = "unsupported_codec"
    NO_AUDIO_TRACK = "no_audio_track"
    TRUNCATED = "truncated"
    PARTIAL_EXTRACTION = "partial_extraction"


@dataclass(frozen=True, slots=True)
class ExtractionWarning:
    code: WarningCode
    message: str
    page_number: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TextSegment:
    """A contiguous span of extracted text with its provenance.

    One segment per PDF page, per CSV row-block, or per transcript cue. Carrying
    provenance at this level is what lets chunking preserve page numbers and
    timestamps (Step 6) instead of reconstructing them later.
    """

    text: str
    page_number: int | None = None
    section_title: str | None = None
    start_time_seconds: float | None = None
    end_time_seconds: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    status: ExtractionStatus
    source_filename: str
    segments: tuple[TextSegment, ...] = ()
    warnings: tuple[ExtractionWarning, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    # Operator-facing reason for FAILED / PROVIDER_UNAVAILABLE. Never contains
    # document content (SEC-10).
    error_message: str | None = None

    @property
    def text(self) -> str:
        """All segments joined. Convenience for callers that want flat text."""
        return "\n\n".join(segment.text for segment in self.segments if segment.text)

    @property
    def total_characters(self) -> int:
        return sum(len(segment.text) for segment in self.segments)

    @property
    def is_usable(self) -> bool:
        return self.status is ExtractionStatus.COMPLETED and bool(self.segments)


class Extractor(ABC):
    """Base class for format-specific extractors."""

    #: Lower-case extensions this extractor handles, e.g. {".pdf"}.
    extensions: frozenset[str] = frozenset()

    @abstractmethod
    def extract(self, path: Path, *, original_filename: str) -> ExtractionResult:
        """Extract text from `path`.

        Implementations must not raise for expected conditions — a corrupt file,
        a missing binary or a disabled provider are all return values, not
        exceptions. Only genuinely unexpected faults should propagate, where the
        pipeline converts them into a FAILED result.
        """

    # -- helpers for subclasses ------------------------------------------

    @staticmethod
    def _unavailable(
        filename: str, message: str, warnings: tuple[ExtractionWarning, ...] = ()
    ) -> ExtractionResult:
        return ExtractionResult(
            status=ExtractionStatus.PROVIDER_UNAVAILABLE,
            source_filename=filename,
            warnings=warnings,
            error_message=message,
        )

    @staticmethod
    def _failed(filename: str, message: str) -> ExtractionResult:
        return ExtractionResult(
            status=ExtractionStatus.FAILED,
            source_filename=filename,
            error_message=message,
        )

    @staticmethod
    def _empty(filename: str, warnings: tuple[ExtractionWarning, ...] = ()) -> ExtractionResult:
        return ExtractionResult(
            status=ExtractionStatus.EMPTY, source_filename=filename, warnings=warnings
        )
