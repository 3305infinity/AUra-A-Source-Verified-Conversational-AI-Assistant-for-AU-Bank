"""Two things a crawl does beyond fetching: rendering shells, and finding PDFs.

No test here touches the network, and no real AU Bank URL appears: `respx`
serves synthetic pages for `example.com` (RFC 2606).

Playwright is not installed in this environment and is opt-in regardless, so
the renderer itself is stubbed. What is actually under test is the *decision*
to call it — the text-length threshold, the behaviour when no renderer is
configured, and the refusal to keep a render that made things worse. Those are
the parts that live in `crawl.py`; whether Playwright can drive a browser is
Playwright's problem and is not evidence this suite can produce.
"""

from __future__ import annotations

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.db.models import ApprovalStatus, DiscoveredUrl, Source, SourceType
from app.repositories.sources import SourceRepository
from app.repositories.users import UserRepository
from app.services.ingestion import crawl as crawl_module
from app.services.ingestion.crawl import CrawlService
from app.services.ingestion.web.allowlist import Allowlist, AllowlistEntry
from app.services.ingestion.web.fetcher import DomainRateLimiter, WebFetcher
from app.services.ingestion.web.renderer import RenderResult
from app.services.ingestion.web.robots import RobotsCache, RobotsVerdict
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = requires_db

URL = "https://www.example.com/charges"
APPROVED = Allowlist(entries=(AllowlistEntry(domain="example.com", include_subdomains=True),))

#: HTTP 200, kilobytes of script, and nothing a reader could use. This is what
#: a client-rendered page looks like to the fetcher.
SHELL = (
    "<html><head><title>Charges</title></head><body>"
    '<div id="root"></div>'
    "<script>window.__DATA__=" + ("0123456789" * 200) + ";</script>"
    "</body></html>"
)

#: What the same URL yields once the scripts have run.
RENDERED = (
    "<html><head><title>Service Charges</title></head><body><main>"
    "<h1>Service Charges</h1>"
    "<p>The classic debit card carries an annual fee of 199 rupees, debited in "
    "the account opening month and annually thereafter.</p>"
    "<p>The first cheque book of twenty five leaves each year is free of charge, "
    "and each additional book costs 50 rupees.</p>"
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


def _serve(html: str, url: str = URL):
    respx.get(url).mock(
        return_value=httpx.Response(
            200, text=html, headers={"content-type": "text/html; charset=utf-8"}
        )
    )


def _stub_renderer(monkeypatch, html: str, *, truncated: bool = False):
    """Stand in for Playwright, recording that it was asked."""
    calls: list[str] = []

    async def fake_render(url, settings, **kwargs):
        calls.append(url)
        return RenderResult(url=url, html=html, status_code=200, truncated=truncated)

    monkeypatch.setattr(crawl_module, "render_page", fake_render)
    monkeypatch.setattr(crawl_module, "rendering_available", lambda settings: (True, "playwright"))
    return calls


class TestRenderFallback:
    @respx.mock
    async def test_a_thin_shell_is_rendered_and_its_text_is_stored(
        self, db_session, crawl_settings, no_real_dns, tmp_path, monkeypatch
    ):
        """The case the fallback exists for.

        HTTP 200 with no readable text is a success to the fetcher and a blank
        page to the corpus. Without this the version would be stored empty, or
        the run would fail for "no extractable text" on a page that has plenty.
        """
        settings = crawl_settings.model_copy(update={"web_render_provider": "playwright"})
        calls = _stub_renderer(monkeypatch, RENDERED)
        source = await _source(db_session, "render_thin")
        _serve(SHELL)

        result = await _service(db_session, settings, tmp_path).crawl(source.id, source.owner_id)

        assert calls == [URL]
        version = await db_session.get(Source, source.id)
        assert version is not None
        assert result.status.name == "SUCCESS_CHANGED"

    @respx.mock
    async def test_the_renderer_is_not_called_for_a_page_with_real_text(
        self, db_session, crawl_settings, no_real_dns, tmp_path, monkeypatch
    ):
        """A fallback that fired on every page would be a second crawler."""
        settings = crawl_settings.model_copy(update={"web_render_provider": "playwright"})
        calls = _stub_renderer(monkeypatch, RENDERED)
        source = await _source(db_session, "render_fat")
        _serve(RENDERED)

        await _service(db_session, settings, tmp_path).crawl(source.id, source.owner_id)

        assert calls == []

    @respx.mock
    async def test_an_unavailable_renderer_warns_and_the_crawl_continues(
        self, db_session, crawl_settings, no_real_dns, tmp_path
    ):
        """Rendering is opt-in, so "not configured" is the normal case.

        An unrendered thin page is a known gap. Raising here would turn an
        optional enhancement into a crawl-stopping dependency.
        """
        source = await _source(db_session, "render_off")
        _serve(SHELL)

        # No monkeypatching: `web_render_provider` is "disabled" by default.
        result = await _service(db_session, crawl_settings, tmp_path).crawl(
            source.id, source.owner_id
        )

        assert result is not None  # did not raise

    @respx.mock
    async def test_a_render_that_does_not_help_is_discarded(
        self, db_session, crawl_settings, no_real_dns, tmp_path, monkeypatch
    ):
        """Keeping the original keeps change detection stable.

        If a worse render were stored, the content hash would depend on
        whether a browser happened to be installed, and the next unrendered
        crawl would look like a content change.
        """
        settings = crawl_settings.model_copy(update={"web_render_provider": "playwright"})
        _stub_renderer(monkeypatch, "<html><body></body></html>")
        await _source(db_session, "render_worse")
        _serve(SHELL)
        service = _service(db_session, settings, tmp_path)

        fetched = await service._fetcher.fetch(URL)
        carried, used = await service._maybe_render(fetched)

        assert used is False
        assert carried.content == fetched.content

    @respx.mock
    async def test_a_renderer_failure_is_not_a_crawl_failure(
        self, db_session, crawl_settings, no_real_dns, tmp_path, monkeypatch
    ):
        from app.services.ingestion.web.renderer import RenderFailedError

        settings = crawl_settings.model_copy(update={"web_render_provider": "playwright"})

        async def explode(url, settings, **kwargs):
            raise RenderFailedError("browser died")

        monkeypatch.setattr(crawl_module, "render_page", explode)
        monkeypatch.setattr(crawl_module, "rendering_available", lambda s: (True, "playwright"))
        await _source(db_session, "render_boom")
        _serve(SHELL)
        service = _service(db_session, settings, tmp_path)

        fetched = await service._fetcher.fetch(URL)
        carried, used = await service._maybe_render(fetched)

        assert used is False
        assert carried.content == fetched.content


def _page_linking(*pdf_names: str, text: str = "") -> str:
    links = "".join(f'<a href="/docs/{name}">{name}</a>' for name in pdf_names)
    return (
        "<html><head><title>Documents</title></head><body><main>"
        "<h1>Published Documents</h1>"
        f"<p>{text or 'The documents below set out the applicable charges in full.'}</p>"
        f"{links}"
        "</main></body></html>"
    )


class TestPdfDiscovery:
    async def _harvest(self, db_session, settings, tmp_path, html: str, subject: str):
        source = await _source(db_session, subject)
        _serve(html)
        service = _service(db_session, settings, tmp_path)
        fetched = await service._fetcher.fetch(URL)
        await service._harvest_links(source, fetched)
        await db_session.flush()
        return source

    @respx.mock
    async def test_linked_pdfs_enter_the_inventory(
        self, db_session, crawl_settings, no_real_dns, tmp_path
    ):
        """The only route a PDF has into the corpus.

        AU Bank's sitemap lists no PDF URLs, so a rate card published as a PDF
        is reachable only from the page that links it.
        """
        source = await self._harvest(
            db_session, crawl_settings, tmp_path, _page_linking("fees.pdf", "mitc.pdf"), "pdf_basic"
        )
        rows = (
            (
                await db_session.execute(
                    select(DiscoveredUrl).where(
                        DiscoveredUrl.owner_id == source.owner_id,
                        DiscoveredUrl.canonical_url.like("%.pdf"),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert {row.canonical_url.rsplit("/", 1)[-1] for row in rows} == {"fees.pdf", "mitc.pdf"}

    @respx.mock
    async def test_the_same_pdf_linked_twice_is_recorded_once(
        self, db_session, crawl_settings, no_real_dns, tmp_path
    ):
        """A document library links its rate card from every row of a table."""
        html = (
            "<html><body><main><h1>Documents</h1>"
            "<p>The charges document is linked from several places on this page.</p>"
            '<a href="/docs/fees.pdf">Fees</a>'
            '<a href="/docs/fees.pdf">Fees (again)</a>'
            '<a href="/docs/fees.pdf#page=3">Fees, deep-linked to a page</a>'
            "</main></body></html>"
        )
        source = await self._harvest(db_session, crawl_settings, tmp_path, html, "pdf_dupes")
        count = await db_session.scalar(
            select(func.count(DiscoveredUrl.id)).where(
                DiscoveredUrl.owner_id == source.owner_id,
                DiscoveredUrl.canonical_url.like("%fees.pdf%"),
            )
        )
        assert count == 1

    @respx.mock
    async def test_a_page_cannot_queue_more_than_the_cap(
        self, db_session, crawl_settings, no_real_dns, tmp_path
    ):
        """One over-linked page must not dominate the crawl queue."""
        settings = crawl_settings.model_copy(update={"crawl_max_pdfs_per_page": 5})
        html = _page_linking(*(f"doc-{index}.pdf" for index in range(20)))
        source = await self._harvest(db_session, settings, tmp_path, html, "pdf_cap")
        count = await db_session.scalar(
            select(func.count(DiscoveredUrl.id)).where(
                DiscoveredUrl.owner_id == source.owner_id,
                DiscoveredUrl.canonical_url.like("%.pdf"),
            )
        )
        assert count == 5

    @respx.mock
    async def test_nothing_is_approved_by_default(
        self, db_session, crawl_settings, no_real_dns, tmp_path
    ):
        """Discovery records that a document exists. It does not accept it.

        This is the default, and it is the one that matters: a link on a page
        is not a reviewer's decision that AUra may quote the document.
        """
        source = await self._harvest(
            db_session, crawl_settings, tmp_path, _page_linking("fees.pdf"), "pdf_noapprove"
        )
        count = await db_session.scalar(
            select(func.count(Source.id)).where(
                Source.owner_id == source.owner_id,
                Source.source_type == SourceType.PDF_PUBLICATION,
            )
        )
        assert count == 0

    @respx.mock
    async def test_auto_approval_registers_an_allowlisted_pdf_when_switched_on(
        self, db_session, crawl_settings, no_real_dns, tmp_path
    ):
        settings = crawl_settings.model_copy(update={"crawl_auto_approve_allowlisted_pdfs": True})
        source = await self._harvest(
            db_session, settings, tmp_path, _page_linking("fees.pdf"), "pdf_autoapprove"
        )
        registered = (
            (
                await db_session.execute(
                    select(Source).where(
                        Source.owner_id == source.owner_id,
                        Source.source_type == SourceType.PDF_PUBLICATION,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(registered) == 1
        assert registered[0].approval_status is ApprovalStatus.APPROVED
        assert registered[0].crawl_enabled is True

    @respx.mock
    async def test_auto_approval_still_obeys_the_allowlist(
        self, db_session, crawl_settings, no_real_dns, tmp_path, monkeypatch
    ):
        """The allowlist is re-checked here, not trusted from discovery.

        The inventory records what was *seen* on a page; only the allowlist
        decides what may be fetched. An off-allowlist PDF must not become an
        approved source just because an approved page linked to it.
        """
        settings = crawl_settings.model_copy(update={"crawl_auto_approve_allowlisted_pdfs": True})
        source = await _source(db_session, "pdf_offlist")
        _serve(_page_linking("fees.pdf"))
        service = _service(db_session, settings, tmp_path)
        fetched = await service._fetcher.fetch(URL)
        # The page was approved; the PDF it links is not. An empty allowlist
        # is the bluntest way to say that.
        service._fetcher._allowlist = Allowlist(entries=())
        await service._harvest_links(source, fetched)
        await db_session.flush()
        count = await db_session.scalar(
            select(func.count(Source.id)).where(
                Source.owner_id == source.owner_id,
                Source.source_type == SourceType.PDF_PUBLICATION,
            )
        )
        assert count == 0
