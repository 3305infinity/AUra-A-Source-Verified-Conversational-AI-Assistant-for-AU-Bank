"""Source versioning and change detection (Phase 2 Step 8).

The guarantee under test is narrow and important: **a failed crawl never
replaces the last good content.** Everything else here supports that — the
version numbering, the one-ACTIVE-at-a-time constraint, and the fact that
`fail_version` leaves the previous version exactly where it was.

Change detection is tested on content hashes rather than on HTTP headers,
because headers are advisory and a bank's fee schedule must not go stale
because a CMS regenerated an ETag.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.models import ApprovalStatus, SourceType, SourceVersion, VersionStatus
from app.repositories.source_versions import SourceVersionRepository
from app.repositories.sources import SourceRepository
from app.repositories.users import UserRepository
from app.services.ingestion.versioning import ChangeDecision, VersioningService
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = requires_db

HASH_A = "a" * 64
HASH_B = "b" * 64
HASH_C = "c" * 64


async def _source(db_session, subject: str = "user_versioning"):
    user = await UserRepository(db_session).get_or_create(TEST_ISSUER, subject)
    return await SourceRepository(db_session).create(
        owner_id=user.id,
        title="Synthetic Charges Page",
        source_type=SourceType.WEB_PAGE,
        canonical_url=f"https://www.example.com/{subject}",
        approval_status=ApprovalStatus.APPROVED,
        domain="example.com",
        crawl_enabled=True,
    )


class TestChangeDetection:
    async def test_the_first_fetch_is_a_first_version(self, db_session):
        source = await _source(db_session, "user_first")
        change = await VersioningService(db_session).detect_change(source, HASH_A)
        assert change.decision is ChangeDecision.FIRST_VERSION
        assert change.requires_processing is True

    async def test_identical_content_is_unchanged(self, db_session):
        """The case that saves the corpus from being re-embedded daily."""
        source = await _source(db_session, "user_same")
        service = VersioningService(db_session)

        first = await service.detect_change(source, HASH_A)
        context = await service.open_version(source, first)
        await service.complete_version(context, source)

        again = await service.detect_change(source, HASH_A)
        assert again.decision is ChangeDecision.UNCHANGED
        assert again.requires_processing is False
        assert again.previous_version_number == 1

    async def test_different_content_is_a_new_version(self, db_session):
        source = await _source(db_session, "user_diff")
        service = VersioningService(db_session)

        context = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(context, source)

        change = await service.detect_change(source, HASH_B)
        assert change.decision is ChangeDecision.NEW_VERSION
        assert change.previous_version_number == 1
        assert change.requires_processing is True

    async def test_reverted_content_is_recognised_as_such(self, db_session):
        """A page rolled back to an earlier state is still a change to apply.

        Flagging it separately means an operator can see a revert rather than
        mistaking it for ordinary churn.
        """
        source = await _source(db_session, "user_revert")
        service = VersioningService(db_session)

        v1 = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(v1, source)
        v2 = await service.open_version(source, await service.detect_change(source, HASH_B))
        await service.complete_version(v2, source)

        change = await service.detect_change(source, HASH_A)
        assert change.decision is ChangeDecision.REVERTED
        assert change.matched_version_number == 1
        assert change.previous_version_number == 2
        assert change.requires_processing is True

    async def test_detection_reads_the_active_row_not_the_cached_column(self, db_session):
        """A drifted cache must not cause a missed update."""
        source = await _source(db_session, "user_drift")
        service = VersioningService(db_session)
        context = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(context, source)

        # Corrupt the denormalised cache only.
        source.current_content_hash = HASH_C
        await db_session.flush()

        change = await service.detect_change(source, HASH_A)
        assert change.decision is ChangeDecision.UNCHANGED


class TestHeaderPreCheck:
    def test_a_matching_etag_suggests_unchanged(self):
        assert VersioningService.headers_suggest_unchanged({"etag": "W/x"}, {"etag": "W/x"}) is True

    def test_a_differing_etag_does_not(self):
        assert (
            VersioningService.headers_suggest_unchanged({"etag": "W/x"}, {"etag": "W/y"}) is False
        )

    def test_absent_headers_never_suggest_unchanged(self):
        """Fail towards doing the work, not towards freezing the content."""
        assert VersioningService.headers_suggest_unchanged(None, {"etag": "x"}) is False
        assert VersioningService.headers_suggest_unchanged({"etag": "x"}, None) is False
        assert VersioningService.headers_suggest_unchanged({}, {}) is False


class TestVersionLifecycle:
    async def test_a_new_version_starts_pending_and_invisible(self, db_session):
        source = await _source(db_session, "user_pending")
        service = VersioningService(db_session)
        context = await service.open_version(source, await service.detect_change(source, HASH_A))

        assert context.version.status is VersionStatus.PENDING
        assert await service.active_version(source) is None

    async def test_promotion_supersedes_the_previous_version(self, db_session):
        source = await _source(db_session, "user_promote")
        service = VersioningService(db_session)

        v1 = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(v1, source)
        v2 = await service.open_version(source, await service.detect_change(source, HASH_B))
        await service.complete_version(v2, source)

        await db_session.refresh(v1.version)
        assert v1.version.status is VersionStatus.SUPERSEDED
        assert v1.version.superseded_at is not None
        assert v2.version.status is VersionStatus.ACTIVE

    async def test_promotion_updates_the_source_caches(self, db_session):
        source = await _source(db_session, "user_cache")
        service = VersioningService(db_session)
        context = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(context, source)

        assert source.current_content_hash == HASH_A
        assert source.current_version_number == 1

    async def test_version_numbers_increment_and_are_never_reused(self, db_session):
        """A failed version still consumes its number, so history stays honest."""
        source = await _source(db_session, "user_numbers")
        service = VersioningService(db_session)

        v1 = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(v1, source)
        v2 = await service.open_version(source, await service.detect_change(source, HASH_B))
        await service.fail_version(v2, "synthetic failure")
        v3 = await service.open_version(source, await service.detect_change(source, HASH_C))

        assert [
            v1.version.version_number,
            v2.version.version_number,
            v3.version.version_number,
        ] == [
            1,
            2,
            3,
        ]

    async def test_two_active_versions_are_impossible(self, db_session):
        """Enforced by the partial unique index, not by application ordering."""
        source = await _source(db_session, "user_oneactive")
        service = VersioningService(db_session)
        repo = SourceVersionRepository(db_session)

        v1 = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(v1, source)

        rogue = await repo.create_pending(
            source_id=source.id, owner_id=source.owner_id, content_hash=HASH_B
        )
        rogue.status = VersionStatus.ACTIVE
        with pytest.raises(IntegrityError):
            await db_session.flush()


class TestFailureNeverDestroysGoodContent:
    async def test_a_failed_version_leaves_the_previous_one_active(self, db_session):
        """The Step 8 guarantee, stated as plainly as it can be tested."""
        source = await _source(db_session, "user_rollback")
        service = VersioningService(db_session)

        good = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(good, source)

        bad = await service.open_version(source, await service.detect_change(source, HASH_B))
        await service.fail_version(bad, "extraction failed")

        active = await service.active_version(source)
        assert active is not None
        assert active.id == good.version.id
        assert active.content_hash == HASH_A
        assert bad.version.status is VersionStatus.FAILED

    async def test_the_source_cache_still_points_at_the_good_version(self, db_session):
        source = await _source(db_session, "user_rollback_cache")
        service = VersioningService(db_session)

        good = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(good, source)
        bad = await service.open_version(source, await service.detect_change(source, HASH_B))
        await service.fail_version(bad, "extraction failed")

        assert source.current_content_hash == HASH_A
        assert source.current_version_number == 1

    async def test_failing_the_active_version_is_refused(self, db_session):
        """Nothing should be able to remove the only readable version."""
        source = await _source(db_session, "user_refuse_fail")
        service = VersioningService(db_session)
        context = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(context, source)

        with pytest.raises(ValueError, match="ACTIVE"):
            await service.fail_version(context, "should not be possible")

        assert context.version.status is VersionStatus.ACTIVE

    async def test_a_repeated_failure_does_not_erode_history(self, db_session):
        source = await _source(db_session, "user_repeat_fail")
        service = VersioningService(db_session)

        good = await service.open_version(source, await service.detect_change(source, HASH_A))
        await service.complete_version(good, source)

        for attempt, content in enumerate((HASH_B, HASH_C), start=1):
            bad = await service.open_version(source, await service.detect_change(source, content))
            await service.fail_version(bad, f"failure {attempt}")

        active = await service.active_version(source)
        assert active is not None and active.content_hash == HASH_A

        rows = (
            (
                await db_session.execute(
                    select(SourceVersion).where(SourceVersion.source_id == source.id)
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 3
        assert sum(1 for r in rows if r.status is VersionStatus.FAILED) == 2


class TestHistory:
    async def test_history_is_newest_first(self, db_session):
        source = await _source(db_session, "user_history")
        service = VersioningService(db_session)
        for content in (HASH_A, HASH_B, HASH_C):
            context = await service.open_version(
                source, await service.detect_change(source, content)
            )
            await service.complete_version(context, source)

        history = await service.history(source)
        assert [v.version_number for v in history] == [3, 2, 1]
        assert history[0].status is VersionStatus.ACTIVE
        assert history[1].status is VersionStatus.SUPERSEDED

    async def test_history_is_owner_scoped(self, db_session):
        """A tenant must not see another tenant's version history."""
        mine = await _source(db_session, "user_mine")
        theirs = await _source(db_session, "user_theirs")
        service = VersioningService(db_session)

        context = await service.open_version(mine, await service.detect_change(mine, HASH_A))
        await service.complete_version(context, mine)

        repo = SourceVersionRepository(db_session)
        assert await repo.count_for_source(theirs.id, theirs.owner_id) == 0
        assert await repo.get_for_owner(context.version.id, theirs.owner_id) is None
