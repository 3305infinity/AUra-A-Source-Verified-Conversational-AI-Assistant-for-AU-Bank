"""The adapter that lets a crawled page use the normal ingestion pipeline."""

from __future__ import annotations

from app.services.ingestion.base import ExtractionStatus
from app.services.ingestion.extractors.html_document import HTMLDocumentExtractor
from app.services.ingestion.registry import build_registry
from app.services.upload_validation import SUPPORTED_EXTENSIONS

PAGE = """
<html><head><title>Service Charges</title></head>
<body><h1>Service Charges</h1>
<p>The classic debit card carries an annual fee of 199 rupees.</p></body></html>
"""


def _write(tmp_path, html: str, name: str = "page.html"):
    path = tmp_path / name
    path.write_text(html, encoding="utf-8")
    return path


class TestExtraction:
    def test_a_stored_page_extracts(self, tmp_path):
        result = HTMLDocumentExtractor().extract(
            _write(tmp_path, PAGE), original_filename="page.html"
        )
        assert result.status is ExtractionStatus.COMPLETED
        assert "annual fee of 199" in result.text

    def test_an_empty_file_reports_empty_not_failed(self, tmp_path):
        result = HTMLDocumentExtractor().extract(
            _write(tmp_path, "", "blank.html"), original_filename="blank.html"
        )
        assert result.status is ExtractionStatus.EMPTY

    def test_a_page_with_no_text_reports_empty(self, tmp_path):
        result = HTMLDocumentExtractor().extract(
            _write(tmp_path, "<html><body><nav>Home</nav></body></html>"),
            original_filename="page.html",
        )
        assert result.status is ExtractionStatus.EMPTY

    def test_a_non_utf8_page_still_decodes(self, tmp_path):
        path = tmp_path / "legacy.html"
        path.write_bytes(
            "<html><body><p>Café charges apply to all accounts.</p></body></html>".encode("cp1252")
        )
        result = HTMLDocumentExtractor().extract(path, original_filename="legacy.html")
        assert result.status is ExtractionStatus.COMPLETED
        assert "charges apply" in result.text


class TestProvenanceBinding:
    def test_the_source_url_reaches_chunk_metadata(self, tmp_path):
        extractor = HTMLDocumentExtractor().for_source(
            "https://www.example.com/charges", "2026-12-15T00:00:00+00:00"
        )
        result = extractor.extract(_write(tmp_path, PAGE), original_filename="page.html")
        assert result.metadata["canonical_url"] == "https://www.example.com/charges"
        assert result.segments[0].metadata["crawled_at"] == "2026-12-15T00:00:00+00:00"

    def test_binding_returns_a_new_instance(self, tmp_path):
        """Concurrent crawl jobs must not overwrite each other's URL."""
        shared = HTMLDocumentExtractor()
        first = shared.for_source("https://a.example.com/x")
        second = shared.for_source("https://b.example.com/y")
        assert first is not shared and second is not first
        assert shared._source_url is None

    def test_an_unbound_extractor_does_not_invent_a_url(self, tmp_path):
        result = HTMLDocumentExtractor().extract(
            _write(tmp_path, PAGE), original_filename="page.html"
        )
        assert result.metadata["canonical_url"] == "page.html"


class TestRegistration:
    def test_html_is_resolvable_through_the_registry(self, test_settings):
        registry = build_registry(test_settings)
        assert isinstance(registry.get("page.html"), HTMLDocumentExtractor)
        assert isinstance(registry.get("page.htm"), HTMLDocumentExtractor)

    def test_html_is_not_an_allowed_upload_type(self):
        """HTML reaches the extractor only via the crawler, never via upload.

        The fetcher has already cleared crawled bytes against the approved
        allowlist. An arbitrary uploaded page has cleared nothing.
        """
        assert ".html" not in SUPPORTED_EXTENSIONS
        assert ".htm" not in SUPPORTED_EXTENSIONS
