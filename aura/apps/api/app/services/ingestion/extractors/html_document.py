"""Extractor for stored HTML, so crawled pages reuse the normal pipeline.

A crawled page is written to storage exactly as fetched, then ingested through
the same `Extractor` contract as an uploaded PDF. That is deliberate: versioning,
chunking, embedding, status tracking and retry all already work against
`ExtractionResult`, and Step 6 says not to create duplicate extractors. The
parsing itself lives in `services/ingestion/web/html.py`; this class is the thin
adapter between the stored file and that function.

Note that `.html` is deliberately **not** on the upload allowlist in
`services/upload_validation.py`. HTML reaches this extractor only via the
crawler, which writes bytes the fetcher has already cleared against the
approved-source allowlist. A user cannot upload arbitrary HTML and have it
parsed; that gate stays shut.
"""

from __future__ import annotations

from pathlib import Path

from app.core.logging import get_logger
from app.services.ingestion.base import (
    ExtractionResult,
    ExtractionStatus,
    Extractor,
)
from app.services.ingestion.extractors.text import decode_bytes
from app.services.ingestion.web.html import extract_html

logger = get_logger(__name__)


class HTMLDocumentExtractor(Extractor):
    """Parses an HTML file on disk into segments.

    `source_url` is supplied by the crawler through the constructor, because the
    stored file no longer knows where it came from. When absent (a direct
    upload) the extractor still works; provenance metadata simply records no
    canonical URL rather than inventing one.
    """

    extensions = frozenset({".html", ".htm"})

    def __init__(self, source_url: str | None = None, crawled_at: str | None = None) -> None:
        self._source_url = source_url
        self._crawled_at = crawled_at

    def for_source(self, source_url: str, crawled_at: str | None = None) -> HTMLDocumentExtractor:
        """Return an extractor bound to one fetched URL.

        A new instance rather than mutation: the registry hands out a single
        shared extractor, and concurrent crawl jobs must not overwrite each
        other's provenance.
        """
        return HTMLDocumentExtractor(source_url=source_url, crawled_at=crawled_at)

    def extract(self, path: Path, *, original_filename: str) -> ExtractionResult:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            return self._failed(original_filename, f"File could not be read: {type(exc).__name__}")

        if not raw:
            return self._empty(original_filename)

        # Pages are frequently served as UTF-8 but occasionally as cp1252;
        # reuse the text extractor's detection rather than a second copy of it.
        html, encoding, lossy = decode_bytes(raw)

        try:
            extraction = extract_html(
                html,
                source_url=self._source_url or original_filename,
                crawled_at=self._crawled_at,
            )
        except Exception as exc:
            # Malformed markup is handled by lxml's recovery mode, so reaching
            # here means something genuinely unexpected. Fail loudly rather than
            # returning an empty document that reads like a blank page.
            logger.warning("html_extraction_failed", error_type=type(exc).__name__)
            return self._failed(
                original_filename, f"HTML could not be parsed: {type(exc).__name__}"
            )

        if not extraction.segments:
            return self._empty(original_filename, extraction.warnings)

        metadata = dict(extraction.metadata)
        metadata["encoding"] = encoding
        metadata["lossy_decode"] = lossy
        metadata["character_count"] = len(extraction.text)

        return ExtractionResult(
            status=ExtractionStatus.COMPLETED,
            source_filename=original_filename,
            segments=extraction.segments,
            warnings=extraction.warnings,
            metadata=metadata,
        )
