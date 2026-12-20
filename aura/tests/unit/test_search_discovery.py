"""Search-API discovery: off by default, licensed when on, never a scraper.

The problem statement lists "publicly indexed official AU Bank URLs" as a
discovery source. This file pins down the three decisions that shape how that
was implemented.

1. **No result-page scraping.** Google, Bing and DuckDuckGo all forbid it and
   all three enforce it with bot controls. Defeating those would be the same
   act this crawler refuses to commit against AU Bank's edge, aimed at a
   different company. Discovery goes through a licensed API with an operator's
   key, or it does not happen.
2. **URLs only, never snippets.** A snippet is a search engine's paraphrase of
   a page. Storing one as bank content would put words in AU Bank's mouth that
   AU Bank never published, so `SearchHit` has no field to put one in.
3. **Off by default, and additive when on.** No key means the null provider,
   which returns nothing without erroring, so a refresh that worked without
   search still works.
"""

from __future__ import annotations

import httpx
import pytest

from app.core.config import Settings
from app.services.ingestion.discovery.search import (
    GoogleCustomSearchProvider,
    NullSearchProvider,
    SearchHit,
    build_search_provider,
)


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "database_url": "postgresql+asyncpg://u:p@localhost:5432/db",
        "auth_jwks_url": "https://example.test/.well-known/jwks.json",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


class TestTheDefaultIsOff:
    """A deployment with no search credential must behave exactly as before."""

    def test_without_the_flag_the_factory_returns_the_null_provider(self) -> None:
        provider = build_search_provider(_settings())
        assert isinstance(provider, NullSearchProvider)
        assert provider.available is False

    def test_enabled_but_unconfigured_still_returns_the_null_provider(self) -> None:
        """A half-set configuration must fail safe, not half-work."""
        provider = build_search_provider(
            _settings(crawl_search_discovery_enabled=True, crawl_search_api_key="")
        )
        assert isinstance(provider, NullSearchProvider)

    def test_a_key_without_an_engine_id_is_not_enough(self) -> None:
        provider = build_search_provider(
            _settings(
                crawl_search_discovery_enabled=True,
                crawl_search_api_key="k",
                crawl_search_engine_id="",
            )
        )
        assert isinstance(provider, NullSearchProvider)

    async def test_the_null_provider_returns_nothing_without_raising(self) -> None:
        """Additive means additive: it cannot fail a refresh."""
        assert await NullSearchProvider().search_site("au.bank.in") == []

    def test_a_configured_key_produces_the_real_provider(self) -> None:
        provider = build_search_provider(
            _settings(
                crawl_search_discovery_enabled=True,
                crawl_search_api_key="key",
                crawl_search_engine_id="engine",
            )
        )
        assert isinstance(provider, GoogleCustomSearchProvider)
        assert provider.available is True


class TestASnippetIsNeverStored:
    """Point 2 above, enforced by the type rather than by discipline."""

    def test_the_hit_has_no_snippet_field(self) -> None:
        assert not hasattr(SearchHit(url="https://www.au.bank.in/"), "snippet")
        assert "snippet" not in SearchHit.__slots__

    async def test_a_returned_snippet_is_dropped_on_the_floor(self) -> None:
        payload = {
            "items": [
                {
                    "link": "https://www.au.bank.in/savings-account",
                    "title": "Savings Account",
                    "snippet": "Minimum balance of Rs 5,000 applies.",
                }
            ]
        }
        provider = GoogleCustomSearchProvider("k", "e", endpoint="https://search.test/v1")
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
        async with httpx.AsyncClient(transport=transport) as client:
            hits = await provider.search_site("www.au.bank.in", client=client)

        assert len(hits) == 1
        assert hits[0].url == "https://www.au.bank.in/savings-account"
        assert hits[0].title == "Savings Account"
        # The figure in that snippet is exactly the kind of thing that must
        # never reach the corpus except from the bank's own document.
        assert "5,000" not in repr(hits[0])


class TestOnlyTheBanksOwnUrlsSurvive:
    """`site:` is a request to the provider, not a guarantee from it."""

    async def _hits(self, links: list[str]) -> list[SearchHit]:
        payload = {"items": [{"link": link} for link in links]}
        provider = GoogleCustomSearchProvider("k", "e", endpoint="https://search.test/v1")
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
        async with httpx.AsyncClient(transport=transport) as client:
            return await provider.search_site("www.au.bank.in", client=client)

    async def test_an_offsite_result_is_discarded(self) -> None:
        hits = await self._hits(["https://www.au.bank.in/ok", "https://evil.test/au.bank.in/fake"])
        assert [hit.url for hit in hits] == ["https://www.au.bank.in/ok"]

    async def test_www_and_bare_host_are_the_same_site(self) -> None:
        """`registrable_domain` strips a leading `www.` and nothing else."""
        hits = await self._hits(["https://au.bank.in/page"])
        assert [hit.url for hit in hits] == ["https://au.bank.in/page"]

    async def test_another_subdomain_is_dropped_and_that_is_deliberate(self) -> None:
        """Not a bug, and not an accident — see `urls.py::registrable_domain`.

        That function is explicitly *not* a public-suffix implementation: it
        lowercases and strips `www.`, nothing more. So a hit on
        `corporate.au.bank.in` does not match a search of `www.au.bank.in` and
        is dropped here.

        Dropping it is the safe direction. Treating it as the same site would
        mean teaching this comparison to span subdomains, and the same widened
        comparison governs which links the crawler is willing to follow. The
        real control is the allowlist, which names hosts explicitly and carries
        its own `include_subdomains` flag; a subdomain the bank wants crawled
        is added there deliberately rather than inferred here.

        The cost is a coverage limitation, recorded as such rather than fixed
        by loosening a boundary check.
        """
        assert await self._hits(["https://corporate.au.bank.in/page"]) == []

    @pytest.mark.parametrize(
        "link",
        [
            "javascript:alert(1)",
            "data:text/html,hi",
            "file:///etc/passwd",
            "not a url",
            "",
        ],
    )
    async def test_an_unusable_link_is_discarded_rather_than_raising(self, link: str) -> None:
        assert await self._hits([link]) == []

    async def test_duplicates_collapse(self) -> None:
        hits = await self._hits(
            ["https://www.au.bank.in/a", "https://www.au.bank.in/a?utm_source=x"]
        )
        assert len(hits) == 1


class TestTheProviderNeverFailsARefresh:
    """Search is additive. An outage there must not break discovery here."""

    async def _hits_for(self, response: httpx.Response) -> list[SearchHit]:
        provider = GoogleCustomSearchProvider("k", "e", endpoint="https://search.test/v1")
        transport = httpx.MockTransport(lambda request: response)
        async with httpx.AsyncClient(transport=transport) as client:
            return await provider.search_site("www.au.bank.in", client=client)

    @pytest.mark.parametrize("status", [400, 401, 403, 429, 500])
    async def test_an_error_status_yields_nothing_rather_than_raising(self, status: int) -> None:
        assert await self._hits_for(httpx.Response(status, json={})) == []

    async def test_unparseable_json_yields_nothing(self) -> None:
        assert await self._hits_for(httpx.Response(200, text="<html>nope</html>")) == []

    async def test_a_payload_without_items_yields_nothing(self) -> None:
        assert await self._hits_for(httpx.Response(200, json={"kind": "customsearch"})) == []

    async def test_a_transport_error_yields_nothing(self) -> None:
        def explode(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route to host")

        provider = GoogleCustomSearchProvider("k", "e", endpoint="https://search.test/v1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(explode)) as client:
            assert await provider.search_site("www.au.bank.in", client=client) == []


class TestTheKeyStaysSecret:
    """The API key is a credential and must not leak into logs or repr."""

    def test_the_key_is_not_in_the_providers_repr(self) -> None:
        provider = GoogleCustomSearchProvider("super-secret-key", "engine")
        assert "super-secret-key" not in repr(provider)

    async def test_the_request_carries_the_key_as_a_parameter(self) -> None:
        """It has to be sent; this pins down *where*, so logging can avoid it."""
        seen: dict[str, str] = {}

        def capture(request: httpx.Request) -> httpx.Response:
            seen.update(dict(request.url.params))
            return httpx.Response(200, json={"items": []})

        provider = GoogleCustomSearchProvider("k", "e", endpoint="https://search.test/v1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
            await provider.search_site("www.au.bank.in", client=client)

        assert seen["key"] == "k"
        assert seen["cx"] == "e"
        assert seen["q"] == "site:www.au.bank.in"


class TestQueryShape:
    async def test_a_query_narrows_within_the_site_restriction(self) -> None:
        seen: dict[str, str] = {}

        def capture(request: httpx.Request) -> httpx.Response:
            seen.update(dict(request.url.params))
            return httpx.Response(200, json={"items": []})

        provider = GoogleCustomSearchProvider("k", "e", endpoint="https://search.test/v1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
            await provider.search_site("www.au.bank.in", query="schedule of charges", client=client)

        assert seen["q"] == "site:www.au.bank.in schedule of charges"

    async def test_a_zero_limit_asks_for_nothing(self) -> None:
        provider = GoogleCustomSearchProvider("k", "e", endpoint="https://search.test/v1")

        def explode(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("no request should be made for limit=0")

        async with httpx.AsyncClient(transport=httpx.MockTransport(explode)) as client:
            assert await provider.search_site("www.au.bank.in", limit=0, client=client) == []
