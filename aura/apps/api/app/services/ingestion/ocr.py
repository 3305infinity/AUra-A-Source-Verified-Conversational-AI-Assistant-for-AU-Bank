"""OCR provider interface and the Tesseract adapter.

Phase 0 found Cook_GPT probing two hard-coded Windows paths for Tesseract and,
on failure, returning `""` — so "this image has no text" and "OCR is not
installed on this server" produced identical results. An operator could not tell
a blank scan from a broken deployment.

Here availability is an explicit, inspectable property. `is_available` performs
a real version check against the binary and caches the answer; when it is False
the extractor returns PROVIDER_UNAVAILABLE with a message naming what is
missing, never empty text.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class OCRProvider(ABC):
    """Interface for optical character recognition."""

    name: str = "base"

    @property
    @abstractmethod
    def is_available(self) -> bool:
        """Whether this provider can actually run right now."""

    @abstractmethod
    def extract_image(self, path: Path) -> str:
        """OCR a standalone image file. Returns extracted text (may be empty)."""

    @abstractmethod
    def extract_pdf_page(self, path: Path, page_number: int) -> str:
        """OCR a single page of a PDF (1-indexed)."""

    @abstractmethod
    def unavailable_reason(self) -> str:
        """Operator-facing explanation of why this provider cannot run."""


class DisabledOCRProvider(OCRProvider):
    """The default. OCR is off, and says so clearly."""

    name = "disabled"

    @property
    def is_available(self) -> bool:
        return False

    def extract_image(self, path: Path) -> str:
        raise RuntimeError("OCR is disabled")

    def extract_pdf_page(self, path: Path, page_number: int) -> str:
        raise RuntimeError("OCR is disabled")

    def unavailable_reason(self) -> str:
        return (
            "OCR is disabled. Set AURA_OCR_PROVIDER=tesseract, install the "
            "'ocr' extra, and ensure the tesseract binary is on PATH."
        )


class TesseractOCRProvider(OCRProvider):
    """Local Tesseract adapter.

    Runs entirely on-device — no image leaves the host, which is why this is
    permitted by default once enabled, unlike the hosted ASR providers.
    """

    name = "tesseract"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._available: bool | None = None
        self._reason = ""

    @property
    def is_available(self) -> bool:
        """Probe once, then cache.

        A real `get_tesseract_version()` call, not a path existence check: a
        present-but-broken binary must report unavailable, which is exactly the
        case a path check gets wrong.
        """
        if self._available is not None:
            return self._available

        try:
            import pytesseract
        except ImportError:
            self._available = False
            self._reason = "pytesseract is not installed (install the 'ocr' extra)."
            return False

        if self._settings.ocr_tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = self._settings.ocr_tesseract_cmd

        try:
            version = pytesseract.get_tesseract_version()
        except Exception as exc:
            self._available = False
            self._reason = (
                "The tesseract binary was not found or failed to run "
                f"({type(exc).__name__}). Install Tesseract and set "
                "AURA_OCR_TESSERACT_CMD if it is not on PATH."
            )
            logger.warning("ocr_unavailable", reason=type(exc).__name__)
            return False

        self._available = True
        logger.info("ocr_available", version=str(version))
        return True

    def unavailable_reason(self) -> str:
        if self._available is None:
            self.is_available  # noqa: B018 - populate the cached reason
        return self._reason or "OCR is unavailable."

    def extract_image(self, path: Path) -> str:
        if not self.is_available:
            raise RuntimeError(self.unavailable_reason())

        import pytesseract
        from PIL import Image

        with Image.open(path) as image:
            # Normalise to RGB: Tesseract handles paletted and CMYK poorly.
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            text = pytesseract.image_to_string(image, lang=self._settings.ocr_languages)
        return str(text).strip()

    def extract_pdf_page(self, path: Path, page_number: int) -> str:
        """OCR one PDF page.

        Rasterisation needs Poppler (`pdftoppm`), a separate system dependency
        from Tesseract. It is imported here rather than at module import so that
        a missing Poppler disables only PDF-page OCR, not image OCR.
        """
        if not self.is_available:
            raise RuntimeError(self.unavailable_reason())

        try:
            from pdf2image import convert_from_path
        except ImportError as exc:
            raise RuntimeError(
                "PDF page OCR requires pdf2image and the Poppler utilities."
            ) from exc

        images = convert_from_path(
            str(path), first_page=page_number, last_page=page_number, dpi=200
        )
        if not images:
            return ""

        import pytesseract

        try:
            text = pytesseract.image_to_string(images[0], lang=self._settings.ocr_languages)
        finally:
            images[0].close()
        return str(text).strip()


def build_ocr_provider(settings: Settings) -> OCRProvider:
    """Construct the configured OCR provider. No implicit fallback."""
    if settings.ocr_provider == "tesseract":
        return TesseractOCRProvider(settings)
    return DisabledOCRProvider()
