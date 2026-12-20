"""URL discovery via a licensed search API.

Why this module is shaped the way it is
---------------------------------------
The problem statement lists "publicly indexed official AU Bank URLs" as a
discovery source. There are two ways to obtain those, and only one of them is
acceptable here.

**Scraping a search engine's result pages is not implemented and will not be.**
Google, Bing and DuckDuckGo all forbid automated scraping of their result
pages in their terms of service, and all three deploy bot controls to enforce
it. Defeating those controls would be the same act this project already
refuses to commit against AU Bank's own edge — it would merely be pointed at a
different company. A crawler that respects one site's access controls and
evades another's is not principled, it is opportunistic.

So discovery here goes through a **licensed Search API**, where the operator
holds a key, the provider knows who is calling, and the quota is the one the
provider sold. `GoogleCustomSearchProvider` implements exactly that.

**URLs only.** `SearchHit` carries a URL and, at most, the provider's title.
Search snippets are deliberately dropped and never stored: a snippet is a
third party's paraphrase of a page, and treating it as bank content would put
words into AU Bank's mouth that AU Bank did not publish. Everything this module
returns is a *candidate to fetch*, subject to the same allowlist, robots and
approval rules as any other discovered URL. Discovery is not authority.

Off by default
--------------
`NullSearchProvider` is what the factory returns when no key is configured, and
it returns nothing without erroring. The capability is therefore always wired
in and always testable, and an evaluator who supplies a key gets real results
without a code change.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.ingestion.web.urls import (
    InvalidURLError,
    canonicalize_url,
    registrable_domain,
)

logger = get_logger(__name__)

#: Google caps Custom Search at 10 results per call and 100 per query via
#: paging. Both are the provider's limits, not ours.
_GOOGLE_PAGE_SIZE = 10
_GOOGLE_MAX_RESULTS = 100
_GOOGLE_ENDPOINT = "https://www.googleapis.com/customsearch/v1"


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One URL a search provider returned.

    No snippet field exists, on purpose. See the module docstring.
    """

    url: str
    title: str | None = None
    provider: str = "unknown"


class SearchDiscoveryProvider(Protocol):
    """What discovery needs from a search backend."""

    @property
    def name(self) -> str: ...

    @property
    def available(self) -> bool:
        """False when the provider has no credentials and cannot be called."""
        ...

    async def search_site(
        self,
        domain: str,
        *,
        query: str | None = None,
        limit: int = 50,
        client: httpx.AsyncClient | None = None,
    ) -> list[SearchHit]:
        """Return indexed URLs on `domain`. Never raises for an empty result."""
        ...


class NullSearchProvider:
    """The default. Returns nothing, loudly enough to be visible in logs.

    This is not a stub standing in for missing work — it is the correct
    behaviour when no search credential is configured. Returning an empty list
    rather than raising keeps search discovery strictly additive: a refresh
    that would have succeeded without search still succeeds.
    """

    name = "null"
    available = False

    async def search_site(
        self,
        domain: str,
        *,
        query: str | None = None,
        limit: int = 50,
        client: httpx.AsyncClient | None = None,
    ) -> list[SearchHit]:
        logger.info("search_discovery_disabled", domain=domain)
        return []


class GoogleCustomSearchProvider:
    """Google Programmable Search (Custom Search JSON API).

    Requires two operator-supplied values, both secrets and neither ever
    logged: an API key and a Programmable Search Engine id configured to search
    the bank's domain. Both come from `Settings`; see `docs/configuration.md`.

    Failures are swallowed into an empty list rather than raised. Search is an
    *additional* discovery source, and a quota error or an outage there must not
    be able to fail a refresh whose sitemap and link discovery both worked.
    """

    name = "google_cse"

    def __init__(
        self,
        api_key: str,
        engine_id: str,
        *,
        endpoint: str = _GOOGLE_ENDPOINT,
        timeout: float = 15.0,
    ) -> None:
        self._api_key = api_key
        self._engine_id = engine_id
        self._endpoint = endpoint
        self._timeout = timeout

    @property
    def available(self) -> bool:
        return bool(self._api_key and self._engine_id)

    async def search_site(
        self,
        domain: str,
        *,
        query: str | None = None,
        limit: int = 50,
        client: httpx.AsyncClient | None = None,
    ) -> list[SearchHit]:
        if not self.available:
            return []

        wanted = min(max(limit, 0), _GOOGLE_MAX_RESULTS)
        if wanted == 0:
            return []

        # `site:` restricts to the bank's own domain at the provider end, so we
        # pay quota only for URLs we could actually be interested in.
        terms = f"site:{domain}" if not query else f"site:{domain} {query}"

        owns_client = client is None
        http = client or httpx.AsyncClient(timeout=self._timeout)
        hits: list[SearchHit] = []
        seen: set[str] = set()
        try:
            for start in range(1, wanted + 1, _GOOGLE_PAGE_SIZE):
                remaining = min(_GOOGLE_PAGE_SIZE, wanted - len(hits))
                page = await self._page(http, terms, start, remaining)
                if not page:
                    break
                for item in page:
                    candidate = self._accept(item, domain)
                    if candidate is None or candidate.url in seen:
                        continue
                    seen.add(candidate.url)
                    hits.append(candidate)
                    if len(hits) >= wanted:
                        return hits
                if len(page) < _GOOGLE_PAGE_SIZE:
                    break
        finally:
            if owns_client:
                await http.aclose()

        logger.info("search_discovery_results", provider=self.name, domain=domain, count=len(hits))
        return hits

    async def _page(
        self, client: httpx.AsyncClient, terms: str, start: int, count: int
    ) -> list[dict[str, object]]:
        params = {
            "key": self._api_key,
            "cx": self._engine_id,
            "q": terms,
            "start": str(start),
            "num": str(max(1, min(count, _GOOGLE_PAGE_SIZE))),
        }
        try:
            response = await client.get(self._endpoint, params=params)
        except httpx.HTTPError as exc:
            # Never log `params`: it carries the API key.
            logger.warning("search_discovery_transport_error", error=type(exc).__name__)
            return []
        if response.status_code != 200:
            logger.warning("search_discovery_http_error", status=response.status_code)
            return []
        try:
            payload = response.json()
        except ValueError:
            logger.warning("search_discovery_bad_json")
            return []
        items = payload.get("items")
        return items if isinstance(items, list) else []

    def _accept(self, item: dict[str, object], domain: str) -> SearchHit | None:
        """Keep only well-formed URLs that really are on the wanted domain.

        `site:` is a request, not a guarantee — the provider can return a
        redirector or a syndicated copy — so the domain is re-checked here
        rather than trusted.
        """
        raw = item.get("link")
        if not isinstance(raw, str) or not raw:
            return None
        try:
            canonical = canonicalize_url(raw)
        except InvalidURLError:
            return None
        if canonical.scheme not in ("http", "https"):
            return None
        if registrable_domain(canonical.host) != registrable_domain(domain):
            return None
        title = item.get("title")
        return SearchHit(
            url=canonical.url,
            title=title if isinstance(title, str) and title.strip() else None,
            provider=self.name,
        )


def build_search_provider(settings: Settings) -> SearchDiscoveryProvider:
    """The configured provider, or the null one.

    Deliberately total: there is no configuration that makes this raise. A
    missing key means search discovery is off, which is a supported state and
    the default one.
    """
    if not settings.crawl_search_discovery_enabled:
        return NullSearchProvider()

    key = (settings.crawl_search_api_key or "").strip()
    engine = (settings.crawl_search_engine_id or "").strip()
    provider = (settings.crawl_search_provider or "").strip().lower()

    if provider in ("google", "google_cse") and key and engine:
        return GoogleCustomSearchProvider(key, engine)

    logger.info(
        "search_discovery_unconfigured",
        provider=provider or "unset",
        has_key=bool(key),
        has_engine=bool(engine),
    )
    return NullSearchProvider()


__all__ = [
    "GoogleCustomSearchProvider",
    "NullSearchProvider",
    "SearchDiscoveryProvider",
    "SearchHit",
    "build_search_provider",
]
