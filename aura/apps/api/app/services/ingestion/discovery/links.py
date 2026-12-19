"""Link and PDF discovery from crawled HTML.

The sitemap is not the whole corpus. AU Bank's sitemap contains 3,403 URLs and
**no PDFs at all**, yet the rate cards, fee schedules and policy documents that
answer most questions are published as PDFs linked from product pages. So PDFs
have to be found the only way they can be: by reading the pages that link them.

This module only *finds* links. It does not fetch them, and nothing it returns
is permission to fetch anything — the allowlist and the approval flow still
decide that. Discovery and authority are kept apart on purpose.

Untrusted input
---------------
Every `href` here came from a remote page. Three things follow:

* Only `http` and `https` survive. `javascript:`, `data:` and `file:` are
  dropped, so a link cannot become a local read or a script evaluation.
* Links are resolved against the page URL and then restricted to the same
  registrable domain. A crawl that follows a page off-site is a crawl that has
  escaped its allowlist.
* Fragments are discarded. `#tab-2` is the same document, and keeping it would
  inflate the inventory with duplicates of pages already held.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urldefrag, urljoin, urlsplit

from app.services.ingestion.web.urls import (
    InvalidURLError,
    canonicalize_url,
    is_customer_specific,
    registrable_domain,
)

__all__ = ["DiscoveredLink", "extract_links"]

_ALLOWED_SCHEMES = frozenset({"http", "https"})

#: Extensions that are never useful to this corpus. Images and archives carry
#: no extractable published terms, and fetching them would spend the crawl
#: budget on bytes nothing can cite.
_IGNORED_EXTENSIONS = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".svg",
        ".webp",
        ".ico",
        ".css",
        ".js",
        ".zip",
        ".exe",
        ".mp4",
        ".woff",
        ".woff2",
        ".ttf",
    }
)


@dataclass(frozen=True, slots=True)
class DiscoveredLink:
    """One usable link found on a page."""

    url: str
    canonical_url: str
    #: Visible anchor text, trimmed. Useful to an operator deciding whether an
    #: unlabelled PDF is a rate card or a brochure.
    anchor_text: str | None
    is_pdf: bool
    #: The page this link was found on.
    found_on: str


def _looks_like_pdf(url: str, anchor_text: str | None) -> bool:
    """Whether a link is worth treating as a PDF before fetching it.

    The extension is the reliable signal. Anchor text is used only as a
    secondary hint for the common `/download/rate-card` style of link that has
    no extension at all, and a wrong guess here is harmless: the content type
    is checked on fetch and the record is corrected then.
    """
    path = urlsplit(url).path.lower()
    if path.endswith(".pdf"):
        return True
    return bool(anchor_text and "pdf" in anchor_text.lower())


def extract_links(
    html: str,
    *,
    page_url: str,
    same_domain_only: bool = True,
) -> list[DiscoveredLink]:
    """Return the usable links on a page, de-duplicated by canonical URL."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")

    page_domain = registrable_domain(urlsplit(page_url).hostname or "")

    found: dict[str, DiscoveredLink] = {}

    for anchor in soup.find_all("a", href=True):
        raw = str(anchor["href"]).strip()
        if not raw:
            continue

        # Resolve relative links against the page, then drop the fragment:
        # `#section` addresses a position in a document we already have.
        absolute, _fragment = urldefrag(urljoin(page_url, raw))
        parts = urlsplit(absolute)

        if parts.scheme.lower() not in _ALLOWED_SCHEMES:
            continue

        path_lower = parts.path.lower()
        if any(path_lower.endswith(extension) for extension in _IGNORED_EXTENSIONS):
            continue

        if same_domain_only and registrable_domain(parts.hostname or "") != page_domain:
            continue

        # A URL that looks customer-specific is never a corpus candidate, and
        # the check belongs here rather than at fetch time so the inventory
        # never records one as a candidate in the first place.
        if is_customer_specific(absolute):
            continue

        try:
            canonical = canonicalize_url(absolute).url
        except InvalidURLError:
            continue

        text = anchor.get_text(" ", strip=True) or None
        if text and len(text) > 300:
            text = text[:300]

        link = DiscoveredLink(
            url=absolute,
            canonical_url=canonical,
            anchor_text=text,
            is_pdf=_looks_like_pdf(absolute, text),
            found_on=page_url,
        )
        # First occurrence wins; a page that links the same document twice
        # should not produce two inventory rows.
        found.setdefault(canonical, link)

    return list(found.values())
