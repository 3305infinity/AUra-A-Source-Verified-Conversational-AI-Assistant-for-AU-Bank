"""Plain-text extraction with safe encoding detection.

Phase 0 noted Cook_GPT used LangChain's `TextLoader` with no explicit encoding,
which raises on any non-UTF-8 input. That matters directly for AUra: Hindi
source material is frequently distributed as UTF-8 with a BOM, and older
material turns up in ISO-8859-1 or CP1252.

Strategy, in order:
1. UTF-8 with BOM handling (`utf-8-sig`) — strict.
2. `charset_normalizer` detection, when installed.
3. A short list of plausible legacy encodings, strict.
4. UTF-8 with `errors="replace"` — always succeeds, and emits an
   ENCODING_FALLBACK warning so the lossy decode is visible rather than silent.

Text is normalised to NFC so that Devanagari combining sequences compare and
chunk consistently. Without this, two visually identical Hindi strings can have
different code-point sequences and fail to match.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path

from app.core.logging import get_logger
from app.services.ingestion.base import (
    ExtractionResult,
    ExtractionStatus,
    ExtractionWarning,
    Extractor,
    TextSegment,
    WarningCode,
)

logger = get_logger(__name__)

_FALLBACK_ENCODINGS = ("utf-8-sig", "utf-16", "cp1252", "iso-8859-1")
# Cap on how much is read for detection.
_DETECT_BYTES = 64 * 1024


def _normalise(text: str) -> str:
    """NFC-normalise and tidy line endings without touching content."""
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Collapse 3+ blank lines; preserves paragraph structure, drops padding.
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip()


def decode_bytes(raw: bytes) -> tuple[str, str, bool]:
    """Decode `raw`. Returns (text, encoding_used, used_lossy_fallback)."""
    try:
        return raw.decode("utf-8-sig"), "utf-8", False
    except UnicodeDecodeError:
        pass

    try:
        from charset_normalizer import from_bytes

        best = from_bytes(raw[:_DETECT_BYTES]).best()
        if best is not None and best.encoding:
            try:
                return raw.decode(best.encoding), str(best.encoding), False
            except (UnicodeDecodeError, LookupError):
                pass
    except ImportError:
        pass

    for encoding in _FALLBACK_ENCODINGS:
        try:
            return raw.decode(encoding), encoding, False
        except (UnicodeDecodeError, LookupError):
            continue

    # Always succeeds. Flagged as lossy so the caller can warn.
    return raw.decode("utf-8", errors="replace"), "utf-8 (replaced)", True


class TextExtractor(Extractor):
    extensions = frozenset({".txt", ".md"})

    def extract(self, path: Path, *, original_filename: str) -> ExtractionResult:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            return self._failed(original_filename, f"File could not be read: {type(exc).__name__}")

        if not raw:
            return self._empty(original_filename)

        text, encoding, lossy = decode_bytes(raw)
        warnings: list[ExtractionWarning] = []
        if lossy:
            warnings.append(
                ExtractionWarning(
                    WarningCode.ENCODING_FALLBACK,
                    "Character encoding could not be determined; some characters "
                    "were replaced. Extracted text may be inaccurate.",
                    detail={"encoding": encoding},
                )
            )

        normalised = _normalise(text)
        if not normalised:
            return self._empty(original_filename, tuple(warnings))

        return ExtractionResult(
            status=ExtractionStatus.COMPLETED,
            source_filename=original_filename,
            segments=(
                TextSegment(
                    text=normalised,
                    metadata={"encoding": encoding, "extraction_method": "text"},
                ),
            ),
            warnings=tuple(warnings),
            metadata={"encoding": encoding, "character_count": len(normalised)},
        )
