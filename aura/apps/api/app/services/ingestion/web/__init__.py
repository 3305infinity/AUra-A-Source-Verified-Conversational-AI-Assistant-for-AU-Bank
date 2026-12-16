"""Controlled webpage ingestion.

Layering, outermost first:

* `urls`      — canonicalisation, SSRF guards, customer-page refusal.
* `allowlist` — the approved-source registry. Empty means nothing is crawlable.
* `robots`    — robots.txt policy, cached per host.
* `fetcher`   — the only component that performs network I/O.
* `html`      — parsing fetched bytes into provenance-carrying segments.
* `renderer`  — optional, disabled-by-default headless fallback.

Nothing here decides *what* to crawl; `services/ingestion/crawl.py` does that
using only sources an operator has explicitly approved.
"""

from app.services.ingestion.web.allowlist import (
    Allowlist,
    AllowlistDecision,
    AllowlistEntry,
    AllowlistError,
    clear_allowlist_cache,
    get_allowlist,
    load_allowlist,
)
from app.services.ingestion.web.fetcher import (
    FetchFailedError,
    FetchRefusedError,
    FetchResult,
    WebFetcher,
)
from app.services.ingestion.web.html import HTMLExtraction, extract_html
from app.services.ingestion.web.renderer import (
    RenderFailedError,
    RenderRefusedError,
    RenderResult,
    RenderUnavailableError,
    render_page,
    rendering_available,
)
from app.services.ingestion.web.robots import RobotsCache
from app.services.ingestion.web.urls import (
    CanonicalURL,
    InvalidURLError,
    canonicalize_url,
    is_customer_specific,
    is_private_host,
    registrable_domain,
)

__all__ = [
    "Allowlist",
    "AllowlistDecision",
    "AllowlistEntry",
    "AllowlistError",
    "CanonicalURL",
    "FetchFailedError",
    "FetchRefusedError",
    "FetchResult",
    "HTMLExtraction",
    "InvalidURLError",
    "RenderFailedError",
    "RenderRefusedError",
    "RenderResult",
    "RenderUnavailableError",
    "RobotsCache",
    "WebFetcher",
    "canonicalize_url",
    "clear_allowlist_cache",
    "extract_html",
    "get_allowlist",
    "is_customer_specific",
    "is_private_host",
    "load_allowlist",
    "registrable_domain",
    "render_page",
    "rendering_available",
]
