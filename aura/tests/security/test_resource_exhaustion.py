"""Resource exhaustion: inputs that are small to send and expensive to process.

The byte caps elsewhere in the system (`max_upload_bytes`,
`crawl_max_response_bytes`) bound how much data arrives. They do not, on their
own, bound how much *work* it costs, and the two come apart badly in exactly
two places:

* **Compressed HTTP responses.** `Content-Length` describes the compressed
  body. A gzip bomb declares a few kilobytes and expands to gigabytes.
* **PDF page trees.** Page objects compress well and share their content
  streams, so a file far inside the upload cap can declare six figures of
  pages. Measured at roughly 0.8 ms/page, and each page becomes a segment that
  is later chunked and embedded — the amplification is in the pipeline
  downstream, not only in the parser.

Both tests below construct the real artefact and run the real code path. The
gzip test uses a loopback socket rather than `respx` because the property under
test is *where httpx's transparent decompression sits relative to the size
counter*, which a mock transport does not reproduce.
"""

from __future__ import annotations

import asyncio
import gzip
import io

import pytest

from app.services.ingestion.base import ExtractionStatus, WarningCode
from app.services.ingestion.extractors.pdf import PDFExtractor
from app.services.ingestion.ocr import DisabledOCRProvider
from app.services.ingestion.web.allowlist import Allowlist, AllowlistEntry
from app.services.ingestion.web.fetcher import (
    DomainRateLimiter,
    FetchRefusedError,
    WebFetcher,
)
from app.services.ingestion.web.robots import RobotsCache, RobotsVerdict


class AllowAllRobots(RobotsCache):
    async def check(self, url, *, client=None):  # type: ignore[override]
        return RobotsVerdict(allowed=True, reason="test override")


# --------------------------------------------------------------------------- #
# Decompressed response size
# --------------------------------------------------------------------------- #


@pytest.fixture
async def gzip_bomb_server():
    """Serves a highly compressible body as `Content-Encoding: gzip`.

    The declared `Content-Length` is the compressed size and is honest — this
    is not a lying server. That is the point: a server can stay entirely within
    the declared-length check and still deliver an enormous body, because the
    declaration describes the wrong number.
    """
    payload = b"A" * (64 * 1024 * 1024)  # 64 MB, compresses to a few KB
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as fh:
        fh.write(payload)
    compressed = buf.getvalue()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.read(2048)
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/html\r\n"
                b"Content-Encoding: gzip\r\n"
                b"Content-Length: " + str(len(compressed)).encode() + b"\r\n"
                b"\r\n" + compressed
            )
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        yield port, len(compressed), len(payload)


class TestCompressedResponseBomb:
    async def test_the_compressed_body_is_small_enough_to_pass_the_declared_check(
        self, gzip_bomb_server
    ):
        """Establishes that the declared-length guard cannot catch this.

        Without this assertion a passing refusal below could simply be the
        `Content-Length` check firing, and the decompression path would be
        untested.
        """
        _, compressed_size, decompressed_size = gzip_bomb_server
        assert compressed_size < 1_048_576 < decompressed_size

    async def test_the_size_cap_counts_decompressed_bytes(
        self, test_settings, gzip_bomb_server, monkeypatch
    ):
        """The streaming counter must see post-decompression bytes.

        httpx decodes `Content-Encoding` before `aiter_bytes` yields, so the
        running total in `_read` is the decompressed size. This test is what
        makes that an asserted property rather than an assumption about a
        library's internals.
        """
        port, _, _ = gzip_bomb_server
        monkeypatch.setattr(
            "app.services.ingestion.web.fetcher.is_private_host", lambda host: False
        )
        settings = test_settings.model_copy(
            update={
                "crawl_min_interval_seconds": 0.0,
                "crawl_respect_robots": False,
                "crawl_max_response_bytes": 1_048_576,
            }
        )
        web = WebFetcher(
            settings,
            allowlist=Allowlist(entries=(AllowlistEntry(domain="127.0.0.1"),)),
            rate_limiter=DomainRateLimiter(0.0),
            robots=AllowAllRobots(user_agent="test", timeout=1.0),
        )
        # The peer check fires first here, which is itself correct behaviour —
        # so the bomb is served from a host the peer check accepts by stubbing
        # only that one call, leaving the size logic untouched.
        monkeypatch.setattr(WebFetcher, "_verify_peer", lambda self, response: _noop())

        with pytest.raises(FetchRefusedError) as exc:
            await web.fetch(f"http://127.0.0.1:{port}/rates")
        assert exc.value.code == "response_too_large"


async def _noop() -> None:
    return None


# --------------------------------------------------------------------------- #
# PDF page-count bomb
# --------------------------------------------------------------------------- #


def _pdf_with_pages(n_pages: int, body: str = "Annual debit card fee 199 rupees") -> bytes:
    """A minimal multi-page PDF whose pages share one content stream.

    Built by hand rather than with a library because the shape being tested is
    precisely the one a generator would not produce: thousands of page objects
    for almost no bytes.
    """
    objs: dict[int, str] = {}
    kids = " ".join(f"{3 + i} 0 R" for i in range(n_pages))
    objs[1] = "<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = f"<< /Type /Pages /Count {n_pages} /Kids [{kids}] >>"
    content = 3 + n_pages
    for i in range(n_pages):
        objs[3 + i] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {content} 0 R /Resources << /Font << /F1 {content + 1} 0 R >> >> >>"
        )
    stream = f"BT /F1 12 Tf 72 720 Td ({body}) Tj ET"
    objs[content] = f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"
    objs[content + 1] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for num in sorted(objs):
        offsets[num] = out.tell()
        out.write(f"{num} 0 obj\n{objs[num]}\nendobj\n".encode())
    xref = out.tell()
    top = max(objs) + 1
    out.write(f"xref\n0 {top}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for num in range(1, top):
        out.write(f"{offsets.get(num, 0):010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {top} /Root 1 0 R >>\nstartxref\n{xref}\n".encode())
    out.write(b"%%EOF\n")
    return out.getvalue()


class TestPDFPageBomb:
    def test_a_page_bomb_fits_well_inside_the_upload_cap(self, tmp_path):
        """The byte cap is not a bound on this attack, which is why a page
        cap had to exist separately."""
        data = _pdf_with_pages(20_000)
        assert len(data) < 26_214_400 // 4

    def test_extraction_stops_at_the_page_limit(self, tmp_path):
        path = tmp_path / "bomb.pdf"
        path.write_bytes(_pdf_with_pages(5000))

        result = PDFExtractor(DisabledOCRProvider(), max_pages=50).extract(
            path, original_filename="charges.pdf"
        )

        assert result.status is ExtractionStatus.COMPLETED
        assert len(result.segments) == 50
        assert result.metadata["pages_extracted"] == 50
        # The declared count is preserved, so nothing downstream can mistake a
        # truncated document for a 50-page one.
        assert result.metadata["page_count"] == 5000
        assert result.metadata["pages_truncated"] is True

    def test_truncation_is_reported_not_silent(self, tmp_path):
        path = tmp_path / "bomb.pdf"
        path.write_bytes(_pdf_with_pages(5000))

        result = PDFExtractor(DisabledOCRProvider(), max_pages=50).extract(
            path, original_filename="charges.pdf"
        )

        truncations = [w for w in result.warnings if w.code is WarningCode.TRUNCATED]
        assert len(truncations) == 1
        assert "5000" in truncations[0].message

    def test_the_banking_content_that_was_read_still_survives(self, tmp_path):
        """A cap must not be a content filter.

        The pages that were extracted must carry their figures intact — a
        resource control that quietly degraded the answer would trade one
        failure for a worse one.
        """
        path = tmp_path / "bomb.pdf"
        path.write_bytes(_pdf_with_pages(5000))

        result = PDFExtractor(DisabledOCRProvider(), max_pages=50).extract(
            path, original_filename="charges.pdf"
        )

        assert "199 rupees" in result.segments[0].text

    def test_an_ordinary_document_is_untouched_by_the_cap(self, tmp_path):
        """No truncation warning and no metadata flag for a normal file."""
        path = tmp_path / "charges.pdf"
        path.write_bytes(_pdf_with_pages(12))

        result = PDFExtractor(DisabledOCRProvider(), max_pages=2000).extract(
            path, original_filename="charges.pdf"
        )

        assert result.metadata["pages_truncated"] is False
        assert result.metadata["page_count"] == 12
        assert not [w for w in result.warnings if w.code is WarningCode.TRUNCATED]
