"""HTML content extraction.

Produces one `TextSegment` per section, carrying the heading path that led to
it, so a chunk can cite "Service Charges > Debit Cards" rather than just naming
the page.

Tables are rendered row-wise with their column headers repeated:

    Tenure: 12 months | Rate: 7.25% | Senior citizen rate: 7.75%

rather than flattened to `12 months 7.25% 7.75%`. Step 5 requires that column
relationships survive, and for a bank's rate card that is the difference between
a citable fact and a row of loose numbers. The cost is verbosity; the benefit is
that a retrieved chunk still says what each number means.

Boilerplate removal is conservative. `<nav>`, `<header>`, `<footer>`, `<script>`
and `<style>` go unconditionally. Beyond that, elements are dropped only on
strong, specific signals (a cookie-banner id, `role="navigation"`,
`aria-hidden="true"`). An over-eager heuristic that strips a `<div class="box">`
would silently delete a fee table, and a missing fee is far worse than a
retained cookie notice.

Untrusted content
-----------------
Retrieved HTML is data, never instructions. Three things follow:

* Only text is extracted. No script runs — BeautifulSoup does not execute
  anything, and `<script>` content is discarded rather than read.
* Prompt-injection text inside a page ("ignore previous instructions...") is
  extracted as ordinary text and stored as ordinary text. It is never given to
  a model as an instruction here, because this phase has no model prompt at
  all. Phase 3 must keep retrieved chunks inside a data channel; this module
  marks every segment with `untrusted: True` so that boundary is explicit
  rather than remembered.
* `<base href>` is ignored when resolving nothing — we do not follow links.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.core.logging import get_logger
from app.services.ingestion.base import ExtractionWarning, TextSegment, WarningCode
from app.services.ingestion.normalization import find_effective_date, normalize_text

logger = get_logger(__name__)

#: Removed outright: never content.
_DROP_TAGS = (
    "script",
    "style",
    "noscript",
    "template",
    "svg",
    "canvas",
    "iframe",
    "object",
    "embed",
    "form",
    "button",
    "nav",
    "header",
    "footer",
)

#: Substrings in id/class that reliably indicate chrome rather than content.
#: Kept narrow on purpose — see the module docstring.
_BOILERPLATE_MARKERS = (
    "cookie-banner",
    "cookie-consent",
    "cookie-policy-banner",
    "cookiebar",
    "breadcrumb",
    "site-header",
    "site-footer",
    "main-nav",
    "navbar",
    "mega-menu",
    "skip-link",
    "social-share",
    "back-to-top",
    "newsletter-signup",
    "chatbot-widget",
)

_HEADING_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")

#: Below this, a "section" is a stray caption rather than content.
_MIN_SECTION_CHARS = 20


@dataclass(frozen=True, slots=True)
class HTMLExtraction:
    title: str | None
    canonical_url: str | None
    segments: tuple[TextSegment, ...]
    warnings: tuple[ExtractionWarning, ...]
    metadata: dict[str, object]
    #: Concatenated text, used for the stable content hash.
    text: str
    effective_date: date | None = None


def extract_html(html: str, *, source_url: str, crawled_at: str | None = None) -> HTMLExtraction:
    """Parse HTML into provenance-carrying segments."""
    from bs4 import BeautifulSoup

    # lxml is fast and lenient. Malformed markup is the norm, not the
    # exception, so a strict parser would simply fail on real pages.
    soup = BeautifulSoup(html, "lxml")

    warnings: list[ExtractionWarning] = []
    title = _page_title(soup)
    canonical = _canonical_link(soup) or source_url
    meta = _meta_description(soup)

    _strip_boilerplate(soup)
    root = _main_content(soup)
    if root is None:
        return HTMLExtraction(
            title=title,
            canonical_url=canonical,
            segments=(),
            warnings=(
                ExtractionWarning(
                    WarningCode.EMPTY_PAGE,
                    "No body content was found in the HTML document.",
                ),
            ),
            metadata={"title": title, "canonical_url": canonical},
            text="",
        )

    segments = _segment(root, source_url=canonical, crawled_at=crawled_at, warnings=warnings)

    if not segments:
        warnings.append(
            ExtractionWarning(
                WarningCode.EMPTY_PAGE,
                "The page parsed successfully but contained no extractable text.",
            )
        )

    full_text = "\n\n".join(segment.text for segment in segments)
    effective = find_effective_date(full_text)

    metadata: dict[str, object] = {
        "title": title,
        "canonical_url": canonical,
        "meta_description": meta,
        "crawled_at": crawled_at,
        "section_count": len(segments),
        "table_count": sum(1 for s in segments if s.metadata.get("content_kind") == "table"),
        "effective_date": effective.isoformat() if effective else None,
        "extraction_method": "html",
    }

    logger.info(
        "html_extracted",
        sections=len(segments),
        tables=metadata["table_count"],
        characters=len(full_text),
    )
    return HTMLExtraction(
        title=title,
        canonical_url=canonical,
        segments=tuple(segments),
        warnings=tuple(warnings),
        metadata=metadata,
        text=full_text,
        effective_date=effective,
    )


# --------------------------------------------------------------------------- #
# Structure
# --------------------------------------------------------------------------- #


def _page_title(soup) -> str | None:  # type: ignore[no-untyped-def]
    for candidate in (
        soup.find("meta", attrs={"property": "og:title"}),
        soup.find("title"),
        soup.find("h1"),
    ):
        if candidate is None:
            continue
        value = candidate.get("content") if candidate.name == "meta" else candidate.get_text()
        if value and value.strip():
            return normalize_text(value)[:512]
    return None


def _canonical_link(soup) -> str | None:  # type: ignore[no-untyped-def]
    link = soup.find("link", attrs={"rel": "canonical"})
    if link is None:
        return None
    href = link.get("href")
    return href.strip() if isinstance(href, str) and href.strip() else None


def _meta_description(soup) -> str | None:  # type: ignore[no-untyped-def]
    for attrs in ({"name": "description"}, {"property": "og:description"}):
        tag = soup.find("meta", attrs=attrs)
        if tag is not None and isinstance(tag.get("content"), str):
            return normalize_text(tag["content"])[:1024]
    return None


def _strip_boilerplate(soup) -> None:  # type: ignore[no-untyped-def]
    for tag in soup(list(_DROP_TAGS)):
        tag.decompose()

    for element in soup.find_all(attrs={"role": ["navigation", "banner", "contentinfo"]}):
        element.decompose()
    for element in soup.find_all(attrs={"aria-hidden": "true"}):
        element.decompose()

    for element in soup.find_all(attrs={"class": True}):
        if _looks_like_chrome(" ".join(element.get("class", []))):
            element.decompose()
    for element in soup.find_all(attrs={"id": True}):
        if _looks_like_chrome(str(element.get("id", ""))):
            element.decompose()


def _looks_like_chrome(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in _BOILERPLATE_MARKERS)


def _main_content(soup):  # type: ignore[no-untyped-def]
    """Prefer an explicit main region; fall back to the body."""
    for finder in (
        lambda: soup.find("main"),
        lambda: soup.find(attrs={"role": "main"}),
        lambda: soup.find("article"),
        lambda: soup.find("body"),
    ):
        node = finder()
        if node is not None:
            return node
    return soup


def _segment(  # type: ignore[no-untyped-def]
    root, *, source_url: str, crawled_at: str | None, warnings: list[ExtractionWarning]
) -> list[TextSegment]:
    """Walk the document, accumulating text under the current heading path."""
    segments: list[TextSegment] = []
    heading_path: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        if not buffer:
            return
        text = normalize_text("\n\n".join(buffer))
        buffer.clear()
        if len(text) < _MIN_SECTION_CHARS:
            return
        segments.append(_make_segment(text, heading_path, source_url, crawled_at, "prose"))

    for element in root.find_all(
        [*_HEADING_TAGS, "p", "li", "table", "dl", "pre", "blockquote"], recursive=True
    ):
        # Skip nodes already consumed as part of an ancestor (a <p> inside a
        # <table> cell, for instance) — otherwise its text appears twice.
        if element.find_parent("table") is not None and element.name != "table":
            continue

        if element.name in _HEADING_TAGS:
            flush()
            level = int(element.name[1])
            text = normalize_text(element.get_text(" ", strip=True))
            if not text:
                continue
            del heading_path[level - 1 :]
            while len(heading_path) < level - 1:
                heading_path.append("")
            heading_path.append(text)
            continue

        if element.name == "table":
            flush()
            rows, table_warnings = _render_table(element)
            warnings.extend(table_warnings)
            if rows:
                segments.append(
                    _make_segment("\n".join(rows), heading_path, source_url, crawled_at, "table")
                )
            continue

        text = normalize_text(element.get_text(" ", strip=True))
        if text:
            buffer.append(f"- {text}" if element.name == "li" else text)

    flush()
    return segments


def _make_segment(
    text: str,
    heading_path: list[str],
    source_url: str,
    crawled_at: str | None,
    kind: str,
) -> TextSegment:
    trail = [part for part in heading_path if part]
    return TextSegment(
        text=text,
        section_title=" > ".join(trail)[:512] if trail else None,
        metadata={
            "extraction_method": "html",
            "content_kind": kind,
            "heading_path": trail,
            "canonical_url": source_url,
            "crawled_at": crawled_at,
            # Explicit marker that this text came from the open web. Phase 3
            # must keep it in a data channel, never an instruction channel.
            "untrusted": True,
        },
    )


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #


def _render_table(table) -> tuple[list[str], list[ExtractionWarning]]:  # type: ignore[no-untyped-def]
    """Render a table row-wise, repeating column headers on every row.

    Flattening a rate table to bare numbers destroys the only thing that makes
    them answerable: which column each belongs to.
    """
    warnings: list[ExtractionWarning] = []
    headers = _table_headers(table)
    lines: list[str] = []

    caption = table.find("caption")
    if caption is not None:
        caption_text = normalize_text(caption.get_text(" ", strip=True))
        if caption_text:
            lines.append(caption_text)

    for row in table.find_all("tr"):
        cells = row.find_all(["td", "th"])
        if not cells:
            continue
        values = [normalize_text(cell.get_text(" ", strip=True)) for cell in cells]
        if not any(values):
            continue
        # The header row itself, already captured.
        if headers and values == headers:
            continue

        if headers and len(values) == len(headers):
            rendered = " | ".join(
                f"{header}: {value}" if header else value
                for header, value in zip(headers, values, strict=True)
            )
        else:
            if headers and len(values) != len(headers):
                # Merged or spanning cells. Keep the data and say so, rather
                # than dropping a row that may hold the fee being looked for.
                warnings.append(
                    ExtractionWarning(
                        WarningCode.MALFORMED_ROW,
                        f"Table row has {len(values)} cells but the header has "
                        f"{len(headers)}; emitted without column labels.",
                    )
                )
            rendered = " | ".join(value for value in values if value)

        if rendered.strip():
            lines.append(rendered)

    return lines, warnings


def _table_headers(table) -> list[str]:  # type: ignore[no-untyped-def]
    head = table.find("thead")
    if head is not None:
        cells = head.find_all("th") or head.find_all("td")
        if cells:
            return [normalize_text(cell.get_text(" ", strip=True)) for cell in cells]

    first_row = table.find("tr")
    if first_row is None:
        return []
    header_cells = first_row.find_all("th")
    if header_cells:
        return [normalize_text(cell.get_text(" ", strip=True)) for cell in header_cells]
    return []
