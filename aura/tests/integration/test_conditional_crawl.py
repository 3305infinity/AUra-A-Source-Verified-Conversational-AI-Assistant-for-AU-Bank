"""Conditional refresh, link harvesting and the depth bound, end to end.

No test here touches the network. `respx` serves synthetic pages for
`example.com` (RFC 2606); no real AU Bank URL appears anywhere.

Three behaviours that only exist once fetching, versioning and the inventory
run together:

* A second crawl of an unchanged page sends `If-None-Match`, is answered 304,
  and must leave the active version, the document and every chunk untouched —
  a 304 carries no body, and treating it as content would retire a working
  fee schedule and replace it with nothing.
* `extract_links` and `sync_links` existed for weeks and were never called from
  the crawl path, so PDFs — which AU Bank's sitemap does not list at all —
  could not enter the inventory. These pin the wiring in place.
* Link harvesting stops at `crawl_max_link_depth`, so one deeply-linked
  template cannot walk a crawl away from the pages it was pointed at.
"""

from __future__ import annotations

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.db.models import (
    ApprovalStatus,
    Chunk,
    CrawlStatus,
    DiscoveredUrl,
    SourceType,
    UrlContentKind,
    VersionStatus,
)
from app.repositories.inventory import DiscoveredUrlRepository
from app.repositories.source_versions import SourceVersionRepository
from app.repositories.sources import SourceRepository
from app.repositories.users import UserRepository
from app.services.ingestion.crawl import CrawlService
from app.services.ingestion.web.allowlist import Allowlist, AllowlistEntry
from app.services.ingestion.web.fetcher import DomainRateLimiter, WebFetcher
from app.services.ingestion.web.robots import RobotsCache, RobotsVerdict
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = requires_db

URL = "https://www.example.com/charges"
APPROVED = Allowlist(entries=(AllowlistEntry(domain="example.com", include_subdomains=True),))


def _page(fee: str = "199", *, links: str = "") -> str:
    """A synthetic charges page. Every figure here is invented."""
    return (
        "<html><head><title>Service Charges</title></head><body><main>"
        "<h1>Service Charges</h1>"
        f"<p>The classic debit card carries an annual fee of {fee} rupees.</p>"
        "<p>The first cheque book of twenty five leaves each year is free of charge.</p>"
        f"{links}"
        "</main></body></html>"
    )


class AllowAllRobots(RobotsCache):
    async def check(self, url, *, client=None):  # type: ignore[override]
        return RobotsVerdict(allowed=True, reason="test override")


@pytest.fixture
def crawl_settings(test_settings):
    return test_settings.model_copy(update={"crawl_min_interval_seconds": 0.0})


@pytest.fixture
def no_real_dns(monkeypatch):
    import socket as socket_module

    from app.services.ingestion.web import urls as urls_module

    def fake(host, port, *args, **kwargs):
        return [(socket_module.AF_INET, socket_module.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(urls_module.socket, "getaddrinfo", fake)


def _service(db_session, settings, tmp_path):
    from app.services.storage.local import LocalStorage

    return CrawlService(
        session=db_session,
        settings=settings,
        fetcher=WebFetcher(
            settings,
            allowlist=APPROVED,
            rate_limiter=DomainRateLimiter(0.0),
            robots=AllowAllRobots(user_agent="test", timeout=1.0),
        ),
        storage=LocalStorage(tmp_path / "crawl-store"),
    )


@pytest.fixture
def service(db_session, crawl_settings, no_real_dns, tmp_path):
    return _service(db_session, crawl_settings, tmp_path)


async def _source(db_session, subject: str, *, url: str = URL):
    user = await UserRepository(db_session).get_or_create(TEST_ISSUER, subject)
    return await SourceRepository(db_session).create(
        owner_id=user.id,
        title="Synthetic Charges Page",
        source_type=SourceType.WEB_PAGE,
        canonical_url=url,
        approval_status=ApprovalStatus.APPROVED,
        domain="example.com",
        crawl_enabled=True,
    )


class TestAnUnchangedPageCostsA304:
    """The point of storing a validator is to be able to not download again."""

    @respx.mock
    async def test_the_second_crawl_sends_if_none_match(self, service, db_session):
        source = await _source(db_session, "cond_send")
        respx.get(URL).mock(
            return_value=httpx.Response(
                200,
                text=_page(),
                headers={"content-type": "text/html; charset=utf-8", "etag": '"v1"'},
            )
        )
        await service.crawl(source.id, source.owner_id)

        route = respx.get(URL).mock(return_value=httpx.Response(304))
        result = await service.crawl(source.id, source.owner_id)

        assert route.calls.last.request.headers.get("if-none-match") == '"v1"'
        assert result.status is CrawlStatus.SUCCESS_UNCHANGED
        assert result.http_status == 304
        assert result.bytes_fetched == 0

    @respx.mock
    async def test_last_modified_is_replayed_when_there_is_no_etag(
        self, service, db_session
    ) -> None:
        source = await _source(db_session, "cond_lastmod")
        stamp = "Wed, 21 Oct 2026 07:28:00 GMT"
        respx.get(URL).mock(
            return_value=httpx.Response(
                200,
                text=_page(),
                headers={"content-type": "text/html; charset=utf-8", "last-modified": stamp},
            )
        )
        await service.crawl(source.id, source.owner_id)

        route = respx.get(URL).mock(return_value=httpx.Response(304))
        await service.crawl(source.id, source.owner_id)

        assert route.calls.last.request.headers.get("if-modified-since") == stamp

    @respx.mock
    async def test_the_first_crawl_is_unconditional(self, service, db_session):
        """There is nothing to ask about yet, so nothing must be asserted."""
        source = await _source(db_session, "cond_first")
        route = respx.get(URL).mock(
            return_value=httpx.Response(
                200, text=_page(), headers={"content-type": "text/html; charset=utf-8"}
            )
        )
        await service.crawl(source.id, source.owner_id)

        request = route.calls.last.request
        assert "if-none-match" not in request.headers
        assert "if-modified-since" not in request.headers


class TestA304DestroysNothing:
    """The failure this guards against would empty a working fee schedule."""

    @respx.mock
    async def test_the_active_version_survives_untouched(self, service, db_session):
        source = await _source(db_session, "cond_keep_version")
        respx.get(URL).mock(
            return_value=httpx.Response(
                200,
                text=_page(),
                headers={"content-type": "text/html; charset=utf-8", "etag": '"v1"'},
            )
        )
        first = await service.crawl(source.id, source.owner_id)

        respx.get(URL).mock(return_value=httpx.Response(304))
        second = await service.crawl(source.id, source.owner_id)

        active = await SourceVersionRepository(db_session).active_for_source(
            source.id, source.owner_id
        )
        assert active is not None
        assert active.status is VersionStatus.ACTIVE
        assert active.version_number == first.version_number
        # The result reports the version we still hold, not "no version".
        assert second.version_number == first.version_number
        assert second.content_hash == active.content_hash

    @respx.mock
    async def test_the_chunks_survive(self, service, db_session):
        """A 304 handled as empty content would retire every one of these."""
        source = await _source(db_session, "cond_keep_chunks")
        respx.get(URL).mock(
            return_value=httpx.Response(
                200,
                text=_page(),
                headers={"content-type": "text/html; charset=utf-8", "etag": '"v1"'},
            )
        )
        await service.crawl(source.id, source.owner_id)

        before = await db_session.scalar(
            select(func.count()).select_from(Chunk).where(Chunk.owner_id == source.owner_id)
        )
        assert before > 0

        respx.get(URL).mock(return_value=httpx.Response(304))
        await service.crawl(source.id, source.owner_id)

        after = await db_session.scalar(
            select(func.count()).select_from(Chunk).where(Chunk.owner_id == source.owner_id)
        )
        assert after == before

    @respx.mock
    async def test_it_counts_as_a_successful_crawl(self, service, db_session):
        """Otherwise the source looks stale forever and is re-crawled nightly."""
        source = await _source(db_session, "cond_success")
        respx.get(URL).mock(
            return_value=httpx.Response(
                200,
                text=_page(),
                headers={"content-type": "text/html; charset=utf-8", "etag": '"v1"'},
            )
        )
        await service.crawl(source.id, source.owner_id)

        respx.get(URL).mock(return_value=httpx.Response(304))
        await service.crawl(source.id, source.owner_id)

        await db_session.refresh(source)
        assert source.last_successful_crawl_at is not None


class TestARefusalIsRecordedAndNotRetried:
    """403 is the live condition on AU Bank's edge. It must stay visible."""

    @respx.mock
    async def test_a_403_fails_without_raising_for_retry(self, service, db_session):
        source = await _source(db_session, "cond_403")
        respx.get(URL).mock(return_value=httpx.Response(403))

        result = await service.crawl(source.id, source.owner_id)

        assert result.status is CrawlStatus.FAILED
        assert result.http_status == 403

    @respx.mock
    async def test_a_404_fails_without_raising_for_retry(self, service, db_session):
        source = await _source(db_session, "cond_404")
        respx.get(URL).mock(return_value=httpx.Response(404))

        result = await service.crawl(source.id, source.owner_id)

        assert result.status is CrawlStatus.FAILED
        assert result.http_status == 404

    @respx.mock
    async def test_a_500_still_raises_so_the_job_retries(self, service, db_session):
        """Transient failures keep their retry behaviour. Only settled ones stop."""
        from app.services.ingestion.web.fetcher import FetchFailedError

        source = await _source(db_session, "cond_500")
        respx.get(URL).mock(return_value=httpx.Response(503))

        with pytest.raises(FetchFailedError):
            await service.crawl(source.id, source.owner_id)

    @respx.mock
    async def test_a_403_leaves_the_previous_version_serving(self, service, db_session):
        """A failed refresh must never cost us content we already had."""
        source = await _source(db_session, "cond_403_keeps")
        respx.get(URL).mock(
            return_value=httpx.Response(
                200, text=_page(), headers={"content-type": "text/html; charset=utf-8"}
            )
        )
        await service.crawl(source.id, source.owner_id)

        respx.get(URL).mock(return_value=httpx.Response(403))
        await service.crawl(source.id, source.owner_id)

        active = await SourceVersionRepository(db_session).active_for_source(
            source.id, source.owner_id
        )
        assert active is not None
        assert active.status is VersionStatus.ACTIVE


class TestLinksAndPdfsEnterTheInventory:
    """This wiring was missing: the functions existed and nothing called them."""

    @respx.mock
    async def test_a_linked_pdf_is_inventoried(self, service, db_session):
        """AU Bank's sitemap lists no PDFs, so this is the only way in."""
        source = await _source(db_session, "links_pdf")
        links = '<a href="/docs/schedule-of-charges.pdf">Schedule of charges</a>'
        respx.get(URL).mock(
            return_value=httpx.Response(
                200, text=_page(links=links), headers={"content-type": "text/html; charset=utf-8"}
            )
        )

        await service.crawl(source.id, source.owner_id)

        row = await DiscoveredUrlRepository(db_session).find_by_canonical(
            source.owner_id, "https://www.example.com/docs/schedule-of-charges.pdf"
        )
        assert row is not None
        assert row.content_kind is UrlContentKind.PDF
        assert row.discovery_method == "page-link"
        assert row.discovered_from_url == URL

    @respx.mock
    async def test_a_same_domain_page_link_is_inventoried_at_depth_one(
        self, service, db_session
    ) -> None:
        source = await _source(db_session, "links_depth1")
        links = '<a href="/savings-account">Savings</a>'
        respx.get(URL).mock(
            return_value=httpx.Response(
                200, text=_page(links=links), headers={"content-type": "text/html; charset=utf-8"}
            )
        )

        await service.crawl(source.id, source.owner_id)

        row = await DiscoveredUrlRepository(db_session).find_by_canonical(
            source.owner_id, "https://www.example.com/savings-account"
        )
        assert row is not None
        assert row.discovery_depth == 1

    @respx.mock
    async def test_an_offsite_link_is_not_inventoried(self, service, db_session):
        """A crawl that follows a page off-site has escaped its allowlist."""
        source = await _source(db_session, "links_offsite")
        links = '<a href="https://elsewhere.test/page">Elsewhere</a>'
        respx.get(URL).mock(
            return_value=httpx.Response(
                200, text=_page(links=links), headers={"content-type": "text/html; charset=utf-8"}
            )
        )

        await service.crawl(source.id, source.owner_id)

        rows = (
            await db_session.scalars(
                select(DiscoveredUrl).where(DiscoveredUrl.owner_id == source.owner_id)
            )
        ).all()
        assert all("elsewhere.test" not in row.canonical_url for row in rows)

    @respx.mock
    async def test_harvesting_does_not_approve_anything(self, service, db_session):
        """Discovery is not authority. A found URL is a candidate, nothing more."""
        source = await _source(db_session, "links_no_approve")
        links = '<a href="/docs/rates.pdf">Rates</a>'
        respx.get(URL).mock(
            return_value=httpx.Response(
                200, text=_page(links=links), headers={"content-type": "text/html; charset=utf-8"}
            )
        )

        await service.crawl(source.id, source.owner_id)

        row = await DiscoveredUrlRepository(db_session).find_by_canonical(
            source.owner_id, "https://www.example.com/docs/rates.pdf"
        )
        assert row is not None
        assert row.source_id is None  # never promoted to a Source

    @respx.mock
    async def test_a_malformed_page_does_not_fail_the_crawl(self, service, db_session):
        """Harvesting is additive; a broken page must not lose us the content."""
        source = await _source(db_session, "links_malformed")
        broken = "<html><body><main><p>A fee of 150 rupees applies to the card.</p>" "<a href="
        respx.get(URL).mock(
            return_value=httpx.Response(
                200, text=broken, headers={"content-type": "text/html; charset=utf-8"}
            )
        )

        result = await service.crawl(source.id, source.owner_id)

        assert result.status is CrawlStatus.SUCCESS_CHANGED


class TestTheDepthBound:
    """Volume is capped elsewhere. This caps *shape*."""

    @respx.mock
    async def test_harvesting_stops_at_the_configured_depth(
        self, db_session, crawl_settings, no_real_dns, tmp_path
    ) -> None:
        settings = crawl_settings.model_copy(update={"crawl_max_link_depth": 0})
        service = _service(db_session, settings, tmp_path)
        source = await _source(db_session, "depth_zero")
        links = '<a href="/deep-page">Deep</a>'
        respx.get(URL).mock(
            return_value=httpx.Response(
                200, text=_page(links=links), headers={"content-type": "text/html; charset=utf-8"}
            )
        )

        result = await service.crawl(source.id, source.owner_id)

        # The page itself still indexes. Only its links are left unexplored.
        assert result.status is CrawlStatus.SUCCESS_CHANGED
        row = await DiscoveredUrlRepository(db_session).find_by_canonical(
            source.owner_id, "https://www.example.com/deep-page"
        )
        assert row is None

    @respx.mock
    async def test_a_generous_depth_still_harvests(
        self, db_session, crawl_settings, no_real_dns, tmp_path
    ) -> None:
        settings = crawl_settings.model_copy(update={"crawl_max_link_depth": 3})
        service = _service(db_session, settings, tmp_path)
        source = await _source(db_session, "depth_three")
        links = '<a href="/deep-page">Deep</a>'
        respx.get(URL).mock(
            return_value=httpx.Response(
                200, text=_page(links=links), headers={"content-type": "text/html; charset=utf-8"}
            )
        )

        await service.crawl(source.id, source.owner_id)

        row = await DiscoveredUrlRepository(db_session).find_by_canonical(
            source.owner_id, "https://www.example.com/deep-page"
        )
        assert row is not None


class TestTheShortestRouteWins:
    """Re-finding a page deeper in the tree does not move it further away."""

    async def test_a_shallower_rediscovery_lowers_the_depth(self, db_session):
        user = await UserRepository(db_session).get_or_create(TEST_ISSUER, "depth_min")
        repo = DiscoveredUrlRepository(db_session)
        url = "https://www.example.com/reachable-two-ways"

        await repo.upsert(
            owner_id=user.id,
            canonical_url=url,
            original_url=url,
            discovery_method="page-link",
            discovery_depth=3,
        )
        row, created = await repo.upsert(
            owner_id=user.id,
            canonical_url=url,
            original_url=url,
            discovery_method="page-link",
            discovery_depth=1,
        )

        assert created is False
        assert row.discovery_depth == 1

    async def test_a_deeper_rediscovery_does_not_raise_the_depth(self, db_session):
        user = await UserRepository(db_session).get_or_create(TEST_ISSUER, "depth_keep")
        repo = DiscoveredUrlRepository(db_session)
        url = "https://www.example.com/shallow-first"

        await repo.upsert(
            owner_id=user.id,
            canonical_url=url,
            original_url=url,
            discovery_method="sitemap",
            discovery_depth=0,
        )
        row, _ = await repo.upsert(
            owner_id=user.id,
            canonical_url=url,
            original_url=url,
            discovery_method="page-link",
            discovery_depth=4,
        )

        assert row.discovery_depth == 0
