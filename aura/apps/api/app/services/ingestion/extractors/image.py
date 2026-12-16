"""Image extraction via the OCR provider interface.

The key behaviour is the distinction Cook_GPT lost: an image the OCR engine read
and found no text in (EMPTY) is reported differently from an image we could not
attempt because OCR is switched off or broken (PROVIDER_UNAVAILABLE).
"""

from __future__ import annotations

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
from app.services.ingestion.ocr import OCRProvider

logger = get_logger(__name__)


class ImageExtractor(Extractor):
    extensions = frozenset({".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif"})

    def __init__(self, ocr: OCRProvider) -> None:
        self._ocr = ocr

    def extract(self, path: Path, *, original_filename: str) -> ExtractionResult:
        # Verify the file really is a decodable image before invoking OCR, so a
        # corrupt file is reported as FAILED rather than as an OCR error.
        dimensions: tuple[int, int] | None = None
        try:
            from PIL import Image

            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                dimensions = image.size
        except ImportError:
            return self._unavailable(
                original_filename, "Image support is not installed (Pillow missing)."
            )
        except Exception as exc:
            return self._failed(
                original_filename,
                f"Image could not be decoded: {type(exc).__name__}",
            )

        metadata = {
            "width": dimensions[0] if dimensions else None,
            "height": dimensions[1] if dimensions else None,
            "ocr_provider": self._ocr.name,
        }

        if not self._ocr.is_available:
            # Not a failure — a capability is off. The file is stored and can be
            # re-processed once OCR is enabled.
            return ExtractionResult(
                status=ExtractionStatus.PROVIDER_UNAVAILABLE,
                source_filename=original_filename,
                warnings=(
                    ExtractionWarning(WarningCode.OCR_UNAVAILABLE, self._ocr.unavailable_reason()),
                ),
                metadata=metadata,
                error_message=self._ocr.unavailable_reason(),
            )

        try:
            text = self._ocr.extract_image(path).strip()
        except Exception as exc:
            logger.warning("image_ocr_failed", error_type=type(exc).__name__)
            return ExtractionResult(
                status=ExtractionStatus.FAILED,
                source_filename=original_filename,
                warnings=(
                    ExtractionWarning(WarningCode.OCR_FAILED, f"OCR failed: {type(exc).__name__}"),
                ),
                metadata=metadata,
                error_message=f"OCR failed: {type(exc).__name__}",
            )

        if not text:
            # OCR ran and genuinely found nothing. Distinct from unavailable.
            return ExtractionResult(
                status=ExtractionStatus.EMPTY,
                source_filename=original_filename,
                metadata=metadata,
                error_message="No text was detected in the image.",
            )

        return ExtractionResult(
            status=ExtractionStatus.COMPLETED,
            source_filename=original_filename,
            segments=(
                TextSegment(
                    text=text,
                    metadata={"extraction_method": "ocr", "ocr_provider": self._ocr.name},
                ),
            ),
            metadata=metadata,
        )
