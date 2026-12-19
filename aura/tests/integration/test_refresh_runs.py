"""Batch refresh runs: concurrency, recovery and the freshness clock.

These protect the operational claims the dashboard makes. Each one corresponds
to a way an operator could be told the corpus is fresh when it is not:

* two schedulers both crawling the site,
* a worker dying and leaving the lock held forever,
* a failed run advancing "last successful crawl",
* an unfinished run being read as a success.

The per-source crawl behaviours — unchanged content not re-embedding, a failed
version never replacing a good one — are already covered by
`tests/integration/test_crawl.py` and `test_versioning.py` and are deliberately
not repeated here.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.db.models import (
    ApprovalStatus,
    RefreshRun,
    RefreshRunStatus,
    RefreshTrigger,
    Source,
    SourceType,
    UrlContentKind,
    UrlInclusion,
    User,
)
from app.repositories.inventory import (
    ConcurrentRefreshError,
    DiscoveredUrlRepository,
    RefreshRunRepository,
)

pytestmark = pytest.mark.db


@pytest_asyncio.fixture
async def owner(db_session) -> uuid.UUID:  # type: ignore[no-untyped-def]
    user = User(auth_issuer="https://test.local", auth_subject=f"owner-{uuid.uuid4()}")
    db_session.add(user)
    await db_session.flush()
    return user.id


@pytest_asyncio.fixture
async def other_owner(db_session) -> uuid.UUID:  # type: ignore[no-untyped-def]
    user = User(auth_issuer="https://test.local", auth_subject=f"other-{uuid.uuid4()}")
    db_session.add(user)
    await db_session.flush()
    return user.id


class TestOnlyOneRefreshAtATime:
    """The lock is a partial unique index, not an application check.

    A check-then-insert has a window two workers can both pass through, and
    two concurrent crawls of the same bank site is precisely the behaviour the
    phase brief forbids.
    """

    async def test_a_second_run_is_refused(self, db_session, owner):
        runs = RefreshRunRepository(db_session)
        await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        await db_session.commit()

        with pytest.raises(ConcurrentRefreshError):
            await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.MANUAL_FULL)

    async def test_a_finished_run_releases_the_lock(self, db_session, owner):
        runs = RefreshRunRepository(db_session)
        first = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        await runs.finish(first, status=RefreshRunStatus.SUCCEEDED)
        await db_session.commit()

        second = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.MANUAL_FULL)
        assert second.status is RefreshRunStatus.RUNNING

    async def test_the_lock_is_per_tenant(self, db_session, owner, other_owner):
        """One tenant's refresh must not block another's."""
        runs = RefreshRunRepository(db_session)
        await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        await db_session.commit()

        theirs = await runs.begin_run(owner_id=other_owner, trigger=RefreshTrigger.SCHEDULED)
        assert theirs.owner_id == other_owner


class TestAnUnfinishedRunIsNeverASuccess:
    async def test_finish_cannot_leave_a_run_running(self, db_session, owner):
        """Otherwise a run could hold the lock while reporting completion."""
        runs = RefreshRunRepository(db_session)
        run = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        with pytest.raises(ValueError):
            await runs.finish(run, status=RefreshRunStatus.RUNNING)

    async def test_a_running_run_is_not_the_last_successful_one(self, db_session, owner):
        runs = RefreshRunRepository(db_session)
        await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        await db_session.commit()
        assert await runs.last_successful(owner) is None

    async def test_a_failed_run_does_not_advance_the_freshness_clock(self, db_session, owner):
        """The central claim behind "last successful crawl" on the dashboard."""
        runs = RefreshRunRepository(db_session)

        good = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        await runs.finish(good, status=RefreshRunStatus.SUCCEEDED)
        await db_session.commit()

        bad = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        await runs.finish(bad, status=RefreshRunStatus.FAILED, failure_summary="HTTP 403 (3)")
        await db_session.commit()

        latest = await runs.last_successful(owner)
        assert latest is not None
        assert latest.id == good.id

    async def test_a_partial_run_does_count_as_successful(self, db_session, owner):
        """It crawled and indexed real pages; it just did not finish everything.
        Treating it as a failure would stall the clock on a working corpus."""
        runs = RefreshRunRepository(db_session)
        run = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        await runs.finish(run, status=RefreshRunStatus.PARTIAL)
        await db_session.commit()

        latest = await runs.last_successful(owner)
        assert latest is not None and latest.id == run.id


class TestRecoveryFromADeadWorker:
    async def test_a_stalled_run_is_reaped_as_interrupted(self, db_session, owner):
        """Without this the lock is held forever and no refresh ever runs again."""
        runs = RefreshRunRepository(db_session)
        run = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        run.heartbeat_at = datetime.now(UTC) - timedelta(hours=3)
        await db_session.flush()

        reaped = await runs.reap_stalled(older_than=timedelta(hours=1))
        await db_session.commit()
        assert reaped == 1

        await db_session.refresh(run)
        assert run.status is RefreshRunStatus.INTERRUPTED
        assert run.finished_at is not None

    async def test_reaping_never_produces_a_success(self, db_session, owner):
        """The reaper can only release a lock, never invent a result."""
        runs = RefreshRunRepository(db_session)
        run = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        run.heartbeat_at = datetime.now(UTC) - timedelta(hours=3)
        await db_session.flush()
        await runs.reap_stalled(older_than=timedelta(hours=1))
        await db_session.commit()

        assert await runs.last_successful(owner) is None

    async def test_a_live_run_is_left_alone(self, db_session, owner):
        runs = RefreshRunRepository(db_session)
        run = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        await db_session.commit()

        assert await runs.reap_stalled(older_than=timedelta(hours=1)) == 0
        await db_session.refresh(run)
        assert run.status is RefreshRunStatus.RUNNING

    async def test_the_lock_can_be_taken_again_after_reaping(self, db_session, owner):
        runs = RefreshRunRepository(db_session)
        dead = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        dead.heartbeat_at = datetime.now(UTC) - timedelta(hours=3)
        await db_session.flush()
        await runs.reap_stalled(older_than=timedelta(hours=1))
        await db_session.commit()

        fresh = await runs.begin_run(owner_id=owner, trigger=RefreshTrigger.SCHEDULED)
        assert fresh.status is RefreshRunStatus.RUNNING


class TestTheCrawlQueue:
    """What a refresh will and will not attempt."""

    async def _inventory_row(
        self,
        session,  # type: ignore[no-untyped-def]
        owner_id: uuid.UUID,
        url: str,
        *,
        inclusion: UrlInclusion = UrlInclusion.INCLUDED,
        approved: bool = True,
    ):
        repository = DiscoveredUrlRepository(session)
        row, _created = await repository.upsert(
            owner_id=owner_id,
            canonical_url=url,
            original_url=url,
            discovery_method="test",
            content_kind=UrlContentKind.HTML,
            inclusion=inclusion,
            exclusion_reason=None if inclusion is not UrlInclusion.EXCLUDED else "test",
            priority=10,
        )
        if approved:
            source = Source(
                owner_id=owner_id,
                canonical_url=url,
                title="Test source",
                source_type=SourceType.WEB_PAGE,
                approval_status=ApprovalStatus.APPROVED,
                domain="www.au.bank.in",
            )
            session.add(source)
            await session.flush()
            await repository.attach_source(row, source.id)
        return row

    async def test_an_unapproved_url_is_not_queued(self, db_session, owner):
        """Discovery proposes; an administrator approves. A relevant URL with
        no approved source is the inventory's normal resting state, and
        queueing it would report hundreds of failures every run."""
        await self._inventory_row(
            db_session, owner, "https://www.au.bank.in/unapproved", approved=False
        )
        queue = await DiscoveredUrlRepository(db_session).next_for_crawl(owner, limit=10)
        assert queue == []

    async def test_an_excluded_url_is_never_queued(self, db_session, owner):
        await self._inventory_row(
            db_session,
            owner,
            "https://www.au.bank.in/blogs/post",
            inclusion=UrlInclusion.EXCLUDED,
        )
        queue = await DiscoveredUrlRepository(db_session).next_for_crawl(owner, limit=10)
        assert queue == []

    async def test_an_approved_relevant_url_is_queued(self, db_session, owner):
        row = await self._inventory_row(db_session, owner, "https://www.au.bank.in/rates")
        queue = await DiscoveredUrlRepository(db_session).next_for_crawl(owner, limit=10)
        assert [item.id for item in queue] == [row.id]

    async def test_a_repeatedly_failing_url_stops_consuming_the_budget(self, db_session, owner):
        """One permanently dead link must not crowd out every other page on
        every run. It stays in the inventory with its reason."""
        row = await self._inventory_row(db_session, owner, "https://www.au.bank.in/gone")
        row.failure_count = 5
        await db_session.flush()

        repository = DiscoveredUrlRepository(db_session)
        assert await repository.next_for_crawl(owner, limit=10) == []

        # And an operator can put it back.
        await repository.reset_failures(owner, [row.id])
        assert len(await repository.next_for_crawl(owner, limit=10)) == 1

    async def test_the_queue_is_tenant_scoped(self, db_session, owner, other_owner):
        await self._inventory_row(db_session, owner, "https://www.au.bank.in/mine")
        queue = await DiscoveredUrlRepository(db_session).next_for_crawl(other_owner, limit=10)
        assert queue == []


class TestInventoryAccounting:
    """The inventory must reconcile, because the report is built from it."""

    async def test_rediscovery_updates_rather_than_duplicates(self, db_session, owner):
        repository = DiscoveredUrlRepository(db_session)
        url = "https://www.au.bank.in/interest-rates"

        _first, created_first = await repository.upsert(
            owner_id=owner,
            canonical_url=url,
            original_url=url,
            discovery_method="sitemap",
            inclusion=UrlInclusion.INCLUDED,
        )
        _second, created_second = await repository.upsert(
            owner_id=owner,
            canonical_url=url,
            original_url=url,
            discovery_method="page-link",
            inclusion=UrlInclusion.INCLUDED,
        )
        await db_session.commit()

        assert created_first is True
        assert created_second is False
        rows = (
            (await db_session.execute(select(RefreshRun).where(RefreshRun.owner_id == owner)))
            .scalars()
            .all()
        )
        assert rows == []  # discovery alone starts no run
        assert await repository.count_for_owner(owner) == 1

    async def test_discovery_does_not_overwrite_observed_crawl_state(self, db_session, owner):
        """A discovery pass has fetched nothing, so it must not clear an HTTP
        status or a content hash that a real crawl established."""
        repository = DiscoveredUrlRepository(db_session)
        url = "https://www.au.bank.in/service-fee"
        row, _ = await repository.upsert(
            owner_id=owner,
            canonical_url=url,
            original_url=url,
            discovery_method="sitemap",
            inclusion=UrlInclusion.INCLUDED,
        )
        await repository.record_attempt(row, succeeded=True, http_status=200, content_hash="a" * 64)
        await db_session.commit()

        await repository.upsert(
            owner_id=owner,
            canonical_url=url,
            original_url=url,
            discovery_method="sitemap",
            inclusion=UrlInclusion.INCLUDED,
        )
        await db_session.commit()
        await db_session.refresh(row)

        assert row.http_status == 200
        assert row.content_hash == "a" * 64
        assert row.last_successful_crawl_at is not None

    async def test_a_failed_attempt_records_its_http_status(self, db_session, owner):
        """ "403" and "connection reset" have different remedies; an inventory
        that recorded neither would leave an operator guessing."""
        repository = DiscoveredUrlRepository(db_session)
        url = "https://www.au.bank.in/blocked"
        row, _ = await repository.upsert(
            owner_id=owner,
            canonical_url=url,
            original_url=url,
            discovery_method="sitemap",
            inclusion=UrlInclusion.INCLUDED,
        )
        await repository.record_attempt(
            row, succeeded=False, http_status=403, failure_reason="Server returned HTTP 403."
        )
        await db_session.commit()

        assert row.http_status == 403
        assert row.failure_count == 1
        assert row.last_successful_crawl_at is None

    async def test_a_success_clears_the_failure_streak(self, db_session, owner):
        repository = DiscoveredUrlRepository(db_session)
        url = "https://www.au.bank.in/recovered"
        row, _ = await repository.upsert(
            owner_id=owner,
            canonical_url=url,
            original_url=url,
            discovery_method="sitemap",
            inclusion=UrlInclusion.INCLUDED,
        )
        await repository.record_attempt(row, succeeded=False, http_status=503)
        await repository.record_attempt(row, succeeded=False, http_status=503)
        assert row.failure_count == 2

        await repository.record_attempt(row, succeeded=True, http_status=200)
        assert row.failure_count == 0
        assert row.failure_reason is None

    async def test_counts_separate_wanted_from_fetched(self, db_session, owner):
        """ "Relevant" and "crawled" are different numbers and must stay so."""
        repository = DiscoveredUrlRepository(db_session)
        for index in range(3):
            await repository.upsert(
                owner_id=owner,
                canonical_url=f"https://www.au.bank.in/page-{index}",
                original_url=f"https://www.au.bank.in/page-{index}",
                discovery_method="sitemap",
                inclusion=UrlInclusion.INCLUDED,
            )
        await db_session.commit()

        counts = await repository.counts_by_inclusion(owner)
        assert counts[UrlInclusion.INCLUDED] == 3
        # Nothing has been fetched, and the count says so.
        assert await repository.count_crawled(owner) == 0
        assert await repository.count_awaiting_approval(owner) == 3


class TestApprovalsReachTheInventory:
    """The join between an administrator's approval and the URL it was about.

    `next_for_crawl` requires `source_id`, and nothing in the application ever
    set it outside a test. The live consequence was a tenant with 195 approved
    AU Bank sources whose every refresh reported zero eligible URLs, so the
    corpus could not fill at all.
    """

    async def _row(self, session, owner_id: uuid.UUID, url: str):  # type: ignore[no-untyped-def]
        row, _created = await DiscoveredUrlRepository(session).upsert(
            owner_id=owner_id,
            canonical_url=url,
            original_url=url,
            discovery_method="test",
            content_kind=UrlContentKind.HTML,
            inclusion=UrlInclusion.INCLUDED,
            exclusion_reason=None,
            priority=10,
        )
        return row

    def _source(
        self,
        owner_id: uuid.UUID,
        url: str,
        *,
        status: ApprovalStatus = ApprovalStatus.APPROVED,
        is_active: bool = True,
    ) -> Source:
        return Source(
            owner_id=owner_id,
            canonical_url=url,
            title="AU Bank page",
            source_type=SourceType.WEB_PAGE,
            approval_status=status,
            is_active=is_active,
            domain="www.au.bank.in",
        )

    async def test_an_approved_source_makes_its_url_crawlable(self, db_session, owner):
        url = "https://www.au.bank.in/debit-card-services"
        row = await self._row(db_session, owner, url)
        db_session.add(self._source(owner, url))
        await db_session.flush()

        repository = DiscoveredUrlRepository(db_session)
        assert await repository.next_for_crawl(owner, limit=10) == []

        linked = await repository.attach_approved_sources(owner)

        assert linked == 1
        queued = await repository.next_for_crawl(owner, limit=10)
        assert [q.id for q in queued] == [row.id]

    async def test_a_pending_source_does_not_make_its_url_crawlable(self, db_session, owner):
        """Linking must not become a back door around the approval gate."""
        url = "https://www.au.bank.in/not-yet-approved"
        await self._row(db_session, owner, url)
        db_session.add(self._source(owner, url, status=ApprovalStatus.PENDING))
        await db_session.flush()

        repository = DiscoveredUrlRepository(db_session)
        assert await repository.attach_approved_sources(owner) == 0
        assert await repository.next_for_crawl(owner, limit=10) == []

    async def test_a_paused_source_is_not_linked(self, db_session, owner):
        """Approved but switched off is still off."""
        url = "https://www.au.bank.in/paused"
        await self._row(db_session, owner, url)
        db_session.add(self._source(owner, url, is_active=False))
        await db_session.flush()

        repository = DiscoveredUrlRepository(db_session)
        assert await repository.attach_approved_sources(owner) == 0

    async def test_another_tenants_approval_does_not_link_my_url(
        self, db_session, owner, other_owner
    ):
        url = "https://www.au.bank.in/shared-path"
        await self._row(db_session, owner, url)
        db_session.add(self._source(other_owner, url))
        await db_session.flush()

        repository = DiscoveredUrlRepository(db_session)
        assert await repository.attach_approved_sources(owner) == 0
        assert await repository.next_for_crawl(owner, limit=10) == []

    async def test_a_url_with_no_source_stays_awaiting_approval(self, db_session, owner):
        await self._row(db_session, owner, "https://www.au.bank.in/orphan")

        repository = DiscoveredUrlRepository(db_session)
        assert await repository.attach_approved_sources(owner) == 0
        assert await repository.count_awaiting_approval(owner) == 1

    async def test_running_it_twice_links_nothing_new(self, db_session, owner):
        """Every refresh calls this; the second run must be a no-op."""
        url = "https://www.au.bank.in/idempotent"
        await self._row(db_session, owner, url)
        db_session.add(self._source(owner, url))
        await db_session.flush()

        repository = DiscoveredUrlRepository(db_session)
        assert await repository.attach_approved_sources(owner) == 1
        assert await repository.attach_approved_sources(owner) == 0
