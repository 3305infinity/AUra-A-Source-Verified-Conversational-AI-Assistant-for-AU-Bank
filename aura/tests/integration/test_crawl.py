"""Crawling a source end to end, with HTTP mocked.

No test here touches the network. `respx` serves synthetic pages for
`example.com` (RFC 2606), and no real AU Bank URL appears anywhere.

What these cover that `test_versioning.py` cannot: the decisions only visible
once fetching, extraction, versioning and the pipeline run together — that a
reflowed page is recognised as unchanged, that a changed page carries its
unchanged chunks' vectors forward instead of re-embedding them, and that a
failed crawl leaves the last good version serving.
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
    Document,
    ProcessingStatus,
    SourceType,
    VersionStatus,
)
from app.repositories.source_versions import CrawlRunRepository, SourceVersionRepository
from app.repositories.sources import SourceRepository
from app.repositories.users import UserRepository
from app.services.ingestion.crawl import CrawlService
from app.services.ingestion.versioning import ChangeDecision
from app.services.ingestion.web.allowlist import Allowlist, AllowlistEntry
from app.services.ingestion.web.fetcher import DomainRateLimiter, WebFetcher
from app.services.ingestion.web.robots import RobotsCache, RobotsVerdict
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = requires_db

URL = "https://www.example.com/charges"

APPROVED = Allowlist(entries=(AllowlistEntry(domain="example.com", include_subdomains=True),))


def _page(fee: str, *, extra: str = "", pretty: bool = False) -> str:
    """A synthetic charges page. Figures are invented."""
    body = (
        "<html><head><title>Service Charges</title></head><body>"
        "<nav>Home Products Careers</nav>"
        "<main>"
        "<h1>Service Charges</h1>"
        "<h2>Debit Cards</h2>"
        f"<p>The classic debit card carries an annual fee of {fee} rupees.</p>"
        "<h2>Cheque Books</h2>"
        "<p>The first cheque book of twenty five leaves each year is free of charge.</p>"
        f"{extra}"
        "</main>"
        "<footer>Registered office address and copyright notice</footer>"
        "</body></html>"
    )
    if pretty:
        # Same content, different whitespace — what a CMS redeploy produces.
        body = body.replace("><", ">\n   <")
    return body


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


@pytest.fixture
def service(db_session, crawl_settings, no_real_dns, tmp_path):
    from app.services.storage.local import LocalStorage

    fetcher = WebFetcher(
        crawl_settings,
        allowlist=APPROVED,
        rate_limiter=DomainRateLimiter(0.0),
        robots=AllowAllRobots(user_agent="test", timeout=1.0),
    )
    return CrawlService(
        session=db_session,
        settings=crawl_settings,
        fetcher=fetcher,
        storage=LocalStorage(tmp_path / "crawl-store"),
    )


async def _source(db_session, subject: str, *, approved: bool = True, url: str = URL):
    user = await UserRepository(db_session).get_or_create(TEST_ISSUER, subject)
    return await SourceRepository(db_session).create(
        owner_id=user.id,
        title="Synthetic Charges Page",
        source_type=SourceType.WEB_PAGE,
        canonical_url=url,
        approval_status=ApprovalStatus.APPROVED if approved else ApprovalStatus.PENDING,
        domain="example.com",
        crawl_enabled=True,
    )


def _serve(html: str, **headers):
    respx.get(URL).mock(
        return_value=httpx.Response(
            200, text=html, headers={"content-type": "text/html; charset=utf-8", **headers}
        )
    )


class TestFirstCrawl:
    @respx.mock
    async def test_a_first_crawl_creates_an_active_version(self, service, db_session):
        source = await _source(db_session, "crawl_first")
        _serve(_page("199"))

        result = await service.crawl(source.id, source.owner_id)

        assert result.status is CrawlStatus.SUCCESS_CHANGED
        assert result.decision is ChangeDecision.FIRST_VERSION
        assert result.version_number == 1
        assert result.chunks_created > 0

        active = await SourceVersionRepository(db_session).active_for_source(
            source.id, source.owner_id
        )
        assert active is not None
        assert active.status is VersionStatus.ACTIVE
        assert active.title == "Service Charges"

    @respx.mock
    async def test_the_document_is_bound_to_its_version(self, service, db_session):
        source = await _source(db_session, "crawl_bound")
        _serve(_page("199"))
        result = await service.crawl(source.id, source.owner_id)

        document = (
            await db_session.execute(select(Document).where(Document.id == result.document_id))
        ).scalar_one()
        assert document.source_id == source.id
        assert document.source_version_id is not None
        assert document.processing_status is ProcessingStatus.COMPLETED

    @respx.mock
    async def test_boilerplate_is_not_indexed(self, service, db_session):
        source = await _source(db_session, "crawl_boiler")
        _serve(_page("199"))
        result = await service.crawl(source.id, source.owner_id)

        chunks = (
            (await db_session.execute(select(Chunk).where(Chunk.document_id == result.document_id)))
            .scalars()
            .all()
        )
        text = " ".join(c.content for c in chunks)
        assert "annual fee of 199" in text
        assert "Careers" not in text
        assert "Registered office" not in text

    @respx.mock
    async def test_chunks_are_marked_untrusted(self, service, db_session):
        """Crawled text is data. Phase 3 must keep it out of the prompt channel."""
        source = await _source(db_session, "crawl_untrusted")
        _serve(_page("199"))
        result = await service.crawl(source.id, source.owner_id)

        chunks = (
            (await db_session.execute(select(Chunk).where(Chunk.document_id == result.document_id)))
            .scalars()
            .all()
        )
        assert chunks
        assert all(c.chunk_metadata.get("untrusted") is True for c in chunks)

    @respx.mock
    async def test_a_crawl_run_is_recorded(self, service, db_session):
        source = await _source(db_session, "crawl_run")
        _serve(_page("199"))
        await service.crawl(source.id, source.owner_id)

        run = await CrawlRunRepository(db_session).latest_for_source(source.id, source.owner_id)
        assert run is not None
        assert run.status is CrawlStatus.SUCCESS_CHANGED
        assert run.finished_at is not None
        assert run.duration_ms is not None


class TestUnchangedContent:
    @respx.mock
    async def test_an_identical_refetch_creates_no_new_version(self, service, db_session):
        source = await _source(db_session, "crawl_same")
        _serve(_page("199"))

        await service.crawl(source.id, source.owner_id)
        second = await service.crawl(source.id, source.owner_id)

        assert second.status is CrawlStatus.SUCCESS_UNCHANGED
        assert second.decision is ChangeDecision.UNCHANGED
        assert second.document_id is None

        count = await SourceVersionRepository(db_session).count_for_source(
            source.id, source.owner_id
        )
        assert count == 1

    @respx.mock
    async def test_reflowed_markup_is_not_a_change(self, service, db_session):
        """A CMS redeploy must not re-embed the corpus.

        This is exactly why the content hash is of normalised text and not of
        the raw bytes: the bytes here genuinely differ.
        """
        source = await _source(db_session, "crawl_reflow")
        _serve(_page("199"))
        first = await service.crawl(source.id, source.owner_id)

        _serve(_page("199", pretty=True))
        second = await service.crawl(source.id, source.owner_id)

        assert first.status is CrawlStatus.SUCCESS_CHANGED
        assert second.status is CrawlStatus.SUCCESS_UNCHANGED

    @respx.mock
    async def test_an_unchanged_crawl_does_not_add_documents(self, service, db_session):
        source = await _source(db_session, "crawl_nodoc")
        _serve(_page("199"))
        await service.crawl(source.id, source.owner_id)

        before = (
            await db_session.execute(
                select(func.count(Document.id)).where(Document.source_id == source.id)
            )
        ).scalar_one()
        await service.crawl(source.id, source.owner_id)
        after = (
            await db_session.execute(
                select(func.count(Document.id)).where(Document.source_id == source.id)
            )
        ).scalar_one()
        assert before == after == 1


class TestChangedContent:
    @respx.mock
    async def test_a_changed_fee_creates_version_two(self, service, db_session):
        source = await _source(db_session, "crawl_changed")
        _serve(_page("199"))
        await service.crawl(source.id, source.owner_id)

        _serve(_page("299"))
        second = await service.crawl(source.id, source.owner_id)

        assert second.status is CrawlStatus.SUCCESS_CHANGED
        assert second.decision is ChangeDecision.NEW_VERSION
        assert second.version_number == 2

        active = await SourceVersionRepository(db_session).active_for_source(
            source.id, source.owner_id
        )
        assert active is not None and active.version_number == 2

    @respx.mock
    async def test_unchanged_sections_reuse_their_vectors(self, service, db_session):
        """Incremental reprocessing, measured rather than asserted in prose.

        Only the debit-card paragraph changes. The cheque-book chunk is
        identical, so its vector is carried forward instead of regenerated.
        """
        source = await _source(db_session, "crawl_reuse")
        _serve(_page("199"))
        first = await service.crawl(source.id, source.owner_id)
        assert first.embeddings_reused == 0

        _serve(_page("299"))
        second = await service.crawl(source.id, source.owner_id)

        assert second.embeddings_reused > 0
        assert second.embeddings_created < second.chunks_created

    @respx.mock
    async def test_the_previous_version_becomes_superseded(self, service, db_session):
        source = await _source(db_session, "crawl_supersede")
        _serve(_page("199"))
        first = await service.crawl(source.id, source.owner_id)
        _serve(_page("299"))
        await service.crawl(source.id, source.owner_id)

        versions = await SourceVersionRepository(db_session).list_for_source(
            source.id, source.owner_id
        )
        by_number = {v.version_number: v for v in versions}
        assert by_number[1].status is VersionStatus.SUPERSEDED
        assert by_number[2].status is VersionStatus.ACTIVE
        assert first.version_number == 1


class TestFailureKeepsTheLastGoodVersion:
    @respx.mock
    async def test_a_failed_reprocess_leaves_version_one_serving(
        self, service, db_session, monkeypatch
    ):
        """The guarantee that matters, exercised through a real crawl."""
        source = await _source(db_session, "crawl_failsafe")
        _serve(_page("199"))
        await service.crawl(source.id, source.owner_id)

        # Make the pipeline fail for the second crawl only.
        from app.services.ingestion import crawl as crawl_module

        class BrokenPipeline:
            async def process(self, *_args, **_kwargs):
                from app.services.ingestion.pipeline import IngestionOutcome

                return IngestionOutcome(
                    document_id=_args[0],
                    status=ProcessingStatus.FAILED,
                    message="synthetic extraction failure",
                )

        monkeypatch.setattr(crawl_module, "build_pipeline", lambda *a, **k: BrokenPipeline())

        _serve(_page("299"))
        result = await service.crawl(source.id, source.owner_id)

        assert result.status is CrawlStatus.FAILED
        assert "synthetic extraction failure" in (result.message or "")

        active = await SourceVersionRepository(db_session).active_for_source(
            source.id, source.owner_id
        )
        assert active is not None
        assert active.version_number == 1
        assert source.current_version_number == 1

    @respx.mock
    async def test_a_page_that_becomes_empty_does_not_replace_good_content(
        self, service, db_session
    ):
        """A redesign that breaks extraction looks exactly like an empty page.

        The refusal happens before a version is even opened: text extraction
        yields nothing, so there is no candidate to promote and no version row
        to clutter the history. The old version simply keeps serving.
        """
        source = await _source(db_session, "crawl_emptied")
        _serve(_page("199"))
        await service.crawl(source.id, source.owner_id)

        _serve("<html><head><title>Charges</title></head><body><nav>Home</nav></body></html>")
        result = await service.crawl(source.id, source.owner_id)

        assert result.status is CrawlStatus.FAILED
        assert "no extractable text" in (result.message or "")

        versions = SourceVersionRepository(db_session)
        active = await versions.active_for_source(source.id, source.owner_id)
        assert active is not None and active.version_number == 1
        # No second version was opened at all.
        assert await versions.count_for_source(source.id, source.owner_id) == 1

    @respx.mock
    async def test_an_empty_first_crawl_fails_rather_than_reporting_success(
        self, service, db_session
    ):
        """Zero extractable text is a failure to report, not a quiet success.

        Reporting SUCCESS here would be the Phase 0 `"Processed file "` bug in
        a new place: a crawl that indexed nothing, described as working.
        """
        source = await _source(db_session, "crawl_empty_first")
        _serve("<html><head><title>Charges</title></head><body><nav>Home</nav></body></html>")
        result = await service.crawl(source.id, source.owner_id)

        assert result.status is CrawlStatus.FAILED
        assert result.chunks_created == 0

    @respx.mock
    async def test_a_binary_that_chunks_to_nothing_does_not_replace_good_content(
        self, service, db_session, monkeypatch
    ):
        """The guard for the non-HTML path.

        A PDF is hashed on raw bytes, so a republished file always looks
        changed. If it then extracts to zero chunks while the live version has
        content, promoting it would swap a rate card for an empty version.
        """
        from app.services.ingestion import crawl as crawl_module
        from app.services.ingestion.pipeline import IngestionOutcome

        source = await _source(db_session, "crawl_binary_empty")
        _serve(_page("199"))
        await service.crawl(source.id, source.owner_id)

        class EmptyPipeline:
            async def process(self, document_id, _owner_id):
                return IngestionOutcome(
                    document_id=document_id,
                    status=ProcessingStatus.COMPLETED,
                    chunks_created=0,
                )

        monkeypatch.setattr(crawl_module, "build_pipeline", lambda *a, **k: EmptyPipeline())

        _serve(_page("299"))
        result = await service.crawl(source.id, source.owner_id)

        assert result.status is CrawlStatus.FAILED
        assert "no indexable text" in (result.message or "")

        active = await SourceVersionRepository(db_session).active_for_source(
            source.id, source.owner_id
        )
        assert active is not None and active.version_number == 1

    @respx.mock
    async def test_a_server_error_is_recorded_and_reraised_for_retry(self, service, db_session):
        """Transport failures must reach the job's retry policy, not be swallowed."""
        from app.services.ingestion.web.fetcher import FetchFailedError

        source = await _source(db_session, "crawl_5xx")
        respx.get(URL).mock(return_value=httpx.Response(503))

        with pytest.raises(FetchFailedError):
            await service.crawl(source.id, source.owner_id)

        run = await CrawlRunRepository(db_session).latest_for_source(source.id, source.owner_id)
        assert run is not None
        assert run.status is CrawlStatus.FAILED
        assert run.http_status == 503

    @respx.mock
    async def test_the_failed_run_survives_the_job_runners_rollback(self, service, db_session):
        """The evidence of a failure must outlive the failure.

        `JobRunner._run_handler` wraps the handler in a transaction and rolls
        it back on any exception. A crawl run recorded and then re-raised is
        therefore discarded unless it is committed first — which is how 92
        real HTTP 403 responses from AU Bank left `crawl_runs` completely
        empty, with the status codes recoverable only from `processing_errors`.

        The assertion that matters is the one after the rollback. The test
        above passes either way, because it reads back through the same
        uncommitted session.

        A 403 no longer *raises*, and that is deliberate. Retrying a refusal
        is the first step of the evasion this crawler does not do, so
        `classify_status` marks 401/403 non-retryable and the crawl returns a
        FAILED result instead of re-raising into the job's retry policy. The
        commit-before-returning is unchanged, so the evidence this test exists
        to protect still outlives the rollback — which is what is asserted
        below. Transient failures keep the old behaviour; see the 503 test
        immediately above, which still expects an exception.
        """
        source = await _source(db_session, "crawl_403_evidence")
        respx.get(URL).mock(return_value=httpx.Response(403))

        result = await service.crawl(source.id, source.owner_id)
        assert result.status is CrawlStatus.FAILED
        assert result.http_status == 403

        # Exactly what the runner does next.
        await db_session.rollback()

        run = await CrawlRunRepository(db_session).latest_for_source(source.id, source.owner_id)
        assert run is not None, "the crawl run was rolled back with the failure"
        assert run.status is CrawlStatus.FAILED
        assert run.http_status == 403
        assert run.finished_at is not None


class TestPolicyRefusals:
    @respx.mock
    async def test_an_unapproved_source_is_skipped_not_failed(self, service, db_session):
        """Retrying would never help, so this must not burn the retry budget."""
        source = await _source(db_session, "crawl_unapproved", approved=False)
        result = await service.crawl(source.id, source.owner_id)

        assert result.status is CrawlStatus.SKIPPED_NOT_APPROVED
        assert result.document_id is None
        assert "approval" in (result.message or "").lower()

    @respx.mock
    async def test_a_domain_outside_the_allowlist_is_skipped(self, service, db_session):
        source = await _source(db_session, "crawl_offlist", url="https://not-approved.test/charges")
        result = await service.crawl(source.id, source.owner_id)
        assert result.status is CrawlStatus.SKIPPED_NOT_APPROVED

    @respx.mock
    async def test_robots_disallow_is_its_own_status(self, service, db_session, crawl_settings):
        """ "Approve the source" and "the site says no" need different remedies."""
        from app.services.storage.local import LocalStorage

        class DenyRobots(RobotsCache):
            async def check(self, url, *, client=None):  # type: ignore[override]
                return RobotsVerdict(allowed=False, reason="Disallowed by robots.txt.")

        source = await _source(db_session, "crawl_robots")
        fetcher = WebFetcher(
            crawl_settings,
            allowlist=APPROVED,
            rate_limiter=DomainRateLimiter(0.0),
            robots=DenyRobots(user_agent="test", timeout=1.0),
        )
        denied = CrawlService(
            session=db_session,
            settings=crawl_settings,
            fetcher=fetcher,
            storage=LocalStorage(crawl_settings.storage_root),
        )
        result = await denied.crawl(source.id, source.owner_id)
        assert result.status is CrawlStatus.SKIPPED_ROBOTS

    @respx.mock
    async def test_a_crawl_of_another_tenants_source_is_refused(self, service, db_session):
        from app.services.ingestion.crawl import CrawlError

        mine = await _source(db_session, "crawl_mine")
        other = await UserRepository(db_session).get_or_create(TEST_ISSUER, "crawl_other")

        with pytest.raises(CrawlError):
            await service.crawl(mine.id, other.id)
