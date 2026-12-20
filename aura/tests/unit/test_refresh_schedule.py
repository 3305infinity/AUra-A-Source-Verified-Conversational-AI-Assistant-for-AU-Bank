"""The 24-hour refresh guarantee, asserted rather than assumed.

The problem statement requires that authorised content be re-crawled "at least
once every 24 hours". That guarantee is made of three separate parts, and a
test that only checked one of them would pass while the guarantee was broken:

1. A beat entry exists that asks whether a refresh is due.
2. The interval it enforces is 24 hours or less.
3. A worker that dies mid-refresh releases its lock, or every later refresh is
   refused forever by the single-RUNNING-run constraint and the guarantee
   quietly stops holding.

The tick interval and the refresh interval are deliberately different numbers.
Beat ticks every 15 minutes and *checks* whether `crawl_default_frequency_hours`
has elapsed, rather than firing a full crawl on a 24-hour timer. Checking
beats firing because a worker that was down at the appointed minute still
catches up on its next tick, where a fired-and-missed schedule would wait
another full day.
"""

from __future__ import annotations

from app.core.config import Settings
from app.services.ingestion.jobs.scheduler import beat_schedule
from app.services.ingestion.jobs.tasks import (
    TASK_DISPATCH_DUE_RETRIES,
    TASK_REAP_STALLED_REFRESHES,
    TASK_SCHEDULE_DUE_REFRESH,
)


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "database_url": "postgresql+asyncpg://u:p@localhost:5432/db",
        "auth_jwks_url": "https://example.test/.well-known/jwks.json",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


class TestTheRefreshIsActuallyScheduled:
    def test_a_refresh_check_is_registered(self) -> None:
        tasks = {entry["task"] for entry in beat_schedule(_settings()).values()}
        assert TASK_SCHEDULE_DUE_REFRESH in tasks

    def test_the_default_interval_satisfies_the_24_hour_requirement(self) -> None:
        """ "At least once every 24 hours" is a ceiling, not a target."""
        assert _settings().crawl_default_frequency_hours <= 24

    def test_the_check_runs_far_more_often_than_the_interval(self) -> None:
        """Otherwise a worker down at the appointed minute waits another day."""
        entry = next(
            value
            for value in beat_schedule(_settings()).values()
            if value["task"] == TASK_SCHEDULE_DUE_REFRESH
        )
        tick_seconds = float(entry["schedule"])  # type: ignore[arg-type]
        interval_seconds = _settings().crawl_default_frequency_hours * 3600
        assert tick_seconds < interval_seconds

    def test_a_shorter_interval_is_configurable(self) -> None:
        """An operator may refresh more often. The ceiling is the requirement."""
        assert _settings(crawl_default_frequency_hours=6).crawl_default_frequency_hours == 6


class TestTheGuaranteeSurvivesAWorkerDying:
    """A held lock is indistinguishable from a running refresh, forever."""

    def test_the_stalled_run_reaper_is_registered(self) -> None:
        tasks = {entry["task"] for entry in beat_schedule(_settings()).values()}
        assert TASK_REAP_STALLED_REFRESHES in tasks

    def test_the_reaper_runs_more_often_than_a_run_goes_stale(self) -> None:
        entry = next(
            value
            for value in beat_schedule(_settings()).values()
            if value["task"] == TASK_REAP_STALLED_REFRESHES
        )
        stale_after_seconds = _settings().crawl_run_stale_after_minutes * 60
        assert float(entry["schedule"]) < stale_after_seconds  # type: ignore[arg-type]

    def test_retries_are_dispatched_on_their_own_cadence(self) -> None:
        tasks = {entry["task"] for entry in beat_schedule(_settings()).values()}
        assert TASK_DISPATCH_DUE_RETRIES in tasks


class TestEveryEntryIsRoutable:
    """A beat entry on the wrong queue is a schedule that silently never runs."""

    def test_every_entry_targets_the_configured_queue(self) -> None:
        settings = _settings(celery_task_queue="aura-ingestion")
        for name, entry in beat_schedule(settings).items():
            options = entry.get("options", {})
            assert isinstance(options, dict), name
            assert options.get("queue") == "aura-ingestion", name

    def test_every_entry_names_a_task(self) -> None:
        for name, entry in beat_schedule(_settings()).items():
            assert entry.get("task"), name
