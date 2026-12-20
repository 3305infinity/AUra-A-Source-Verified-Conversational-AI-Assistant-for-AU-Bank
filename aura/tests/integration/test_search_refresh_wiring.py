"""Search discovery is wired into the refresh, not merely implemented.

`extract_links` and `sync_links` sat in the tree for weeks, fully written and
fully unit-tested, and were never called from the crawl path — so PDFs could
not enter the inventory at all. That is the specific failure this file guards
against for the search source: an interface that exists, passes its own tests,
and is never reached by the pipeline it was built for.

Every provider here is a stub. No network call is made and no API key is used.
"""

from __future__ import annotations

import pytest

from app.db.models import DiscoveredUrl
from app.repositories.inventory import DiscoveredUrlRepository
from app.repositories.users import UserRepository
from app.services.ingestion.discovery.search import SearchHit
from app.services.ingestion.refresh import RefreshService
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = requires_db


class StubProvider:
    """Stands in for a licensed API. Records what it was asked."""

    name = "stub"

    def __init__(self, hits: list[SearchHit], *, available: bool = True) -> None:
        self._hits = hits
        self.available = available
        self.asked: list[str] = []

    async def search_site(self, domain, *, query=None, limit=50, client=None):
        self.asked.append(domain)
        return self._hits


class ExplodingProvider:
    """A provider having a bad day. Must not take the refresh down with it."""

    name = "exploding"
    available = True

    def __init__(self) -> None:
        self.asked: list[str] = []

    async def search_site(self, domain, *, query=None, limit=50, client=None):
        self.asked.append(domain)
        raise RuntimeError("quota exceeded")


@pytest.fixture
def settings_with_search(test_settings):
    return test_settings.model_copy(
        update={
            "crawl_search_discovery_enabled": True,
            "crawl_search_provider": "google_cse",
            "crawl_search_api_key": "test-key",
            "crawl_search_engine_id": "test-engine",
            "crawl_sitemap_roots": ["https://www.example.com/sitemap-index.xml"],
        }
    )


def _patch_provider(monkeypatch, provider) -> None:
    from app.services.ingestion import refresh as refresh_module

    monkeypatch.setattr(refresh_module, "build_search_provider", lambda settings: provider)


async def _owner(db_session, subject: str):
    return await UserRepository(db_session).get_or_create(TEST_ISSUER, subject)


class TestTheRefreshActuallyAsks:
    async def test_search_hits_reach_the_inventory(
        self, db_session, settings_with_search, monkeypatch
    ) -> None:
        provider = StubProvider(
            [SearchHit(url="https://www.example.com/found-by-search", provider="stub")]
        )
        _patch_provider(monkeypatch, provider)
        owner = await _owner(db_session, "search_wiring_hit")
        service = RefreshService(session=db_session, settings=settings_with_search)

        report = await service._discover_via_search(owner_id=owner.id)

        assert provider.asked == ["www.example.com"]
        assert report is not None
        assert report.seen == 1

        row = await DiscoveredUrlRepository(db_session).find_by_canonical(
            owner.id, "https://www.example.com/found-by-search"
        )
        assert row is not None
        assert row.discovery_method == "search"

    async def test_a_search_hit_is_a_candidate_not_an_approval(
        self, db_session, settings_with_search, monkeypatch
    ) -> None:
        """Discovery is not authority — the approval gate still decides."""
        _patch_provider(
            monkeypatch,
            StubProvider([SearchHit(url="https://www.example.com/unapproved")]),
        )
        owner = await _owner(db_session, "search_wiring_candidate")
        service = RefreshService(session=db_session, settings=settings_with_search)

        await service._discover_via_search(owner_id=owner.id)

        row = await DiscoveredUrlRepository(db_session).find_by_canonical(
            owner.id, "https://www.example.com/unapproved"
        )
        assert row is not None
        assert row.source_id is None

    async def test_a_seed_from_search_sits_at_depth_zero(
        self, db_session, settings_with_search, monkeypatch
    ) -> None:
        _patch_provider(monkeypatch, StubProvider([SearchHit(url="https://www.example.com/seed")]))
        owner = await _owner(db_session, "search_wiring_depth")
        service = RefreshService(session=db_session, settings=settings_with_search)

        await service._discover_via_search(owner_id=owner.id)

        row = await DiscoveredUrlRepository(db_session).find_by_canonical(
            owner.id, "https://www.example.com/seed"
        )
        assert row is not None
        assert row.discovery_depth == 0


class TestItIsStrictlyAdditive:
    async def test_an_unavailable_provider_is_a_no_op(
        self, db_session, settings_with_search, monkeypatch
    ) -> None:
        provider = StubProvider([], available=False)
        _patch_provider(monkeypatch, provider)
        owner = await _owner(db_session, "search_wiring_off")
        service = RefreshService(session=db_session, settings=settings_with_search)

        assert await service._discover_via_search(owner_id=owner.id) is None
        assert provider.asked == []

    async def test_a_failing_provider_does_not_raise(
        self, db_session, settings_with_search, monkeypatch
    ) -> None:
        """A quota error must not fail a refresh the sitemap already served."""
        provider = ExplodingProvider()
        _patch_provider(monkeypatch, provider)
        owner = await _owner(db_session, "search_wiring_boom")
        service = RefreshService(session=db_session, settings=settings_with_search)

        report = await service._discover_via_search(owner_id=owner.id)

        assert provider.asked == ["www.example.com"]
        assert report is not None
        assert report.seen == 0

    async def test_a_failing_provider_writes_nothing(
        self, db_session, settings_with_search, monkeypatch
    ) -> None:
        _patch_provider(monkeypatch, ExplodingProvider())
        owner = await _owner(db_session, "search_wiring_boom_empty")
        service = RefreshService(session=db_session, settings=settings_with_search)

        await service._discover_via_search(owner_id=owner.id)

        from sqlalchemy import func, select

        count = await db_session.scalar(
            select(func.count())
            .select_from(DiscoveredUrl)
            .where(DiscoveredUrl.owner_id == owner.id)
        )
        assert count == 0
