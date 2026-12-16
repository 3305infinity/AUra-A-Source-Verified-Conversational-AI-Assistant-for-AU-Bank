"""Real Celery/Redis dispatch tests.

Separate from `test_jobs.py` on purpose. Those tests use the inline queue and
prove the *execution* logic; nothing in them says anything about whether a
message reaches a broker. These tests use a real Redis and are **skipped, not
passed**, when one is not reachable.

They deliberately do not start a worker. What is under test here is dispatch:
that a message is published, that the broker is probed honestly, and — most
importantly — that a reachable broker with no workers is reported as unhealthy
rather than as fine.
"""

from __future__ import annotations

import os
import socket
import uuid
from urllib.parse import urlparse

import pytest

from app.core.config import Environment, Settings
from app.services.ingestion.jobs.queue import CeleryJobQueue, build_job_queue

REDIS_URL = os.getenv("AURA_REDIS_URL", "redis://localhost:6380/0")


def _redis_reachable(url: str) -> bool:
    """Cheap TCP probe, so an absent broker costs a few milliseconds."""
    parsed = urlparse(url)
    try:
        with socket.create_connection(
            (parsed.hostname or "localhost", parsed.port or 6379), timeout=1.5
        ):
            return True
    except OSError:
        return False


REDIS_AVAILABLE = _redis_reachable(REDIS_URL)

requires_redis = pytest.mark.skipif(
    not REDIS_AVAILABLE,
    reason=(
        f"Redis is not reachable at {REDIS_URL}. Start it with "
        "`docker compose up -d redis`. Celery dispatch is NOT verified without it."
    ),
)

pytestmark = [pytest.mark.redis, requires_redis]


@pytest.fixture
def celery_settings(tmp_path) -> Settings:
    return Settings(
        env=Environment.test,
        job_queue="celery",
        redis_url=REDIS_URL,
        celery_task_queue="aura-test-dispatch",
        storage_root=tmp_path / "storage",
    )


class TestCeleryDispatch:
    async def test_message_is_published_to_the_broker(self, celery_settings):
        queue = CeleryJobQueue(celery_settings)
        outcome = await queue.enqueue_document_ingest(
            job_id=uuid.uuid4(), owner_id=uuid.uuid4(), document_id=uuid.uuid4()
        )
        assert outcome.dispatched is True
        assert outcome.broker_task_id
        assert outcome.executed_inline is False

    async def test_crawl_messages_dispatch_too(self, celery_settings):
        queue = CeleryJobQueue(celery_settings)
        outcome = await queue.enqueue_source_crawl(
            job_id=uuid.uuid4(), owner_id=uuid.uuid4(), source_id=uuid.uuid4()
        )
        assert outcome.dispatched is True

    async def test_broker_is_reported_reachable(self, celery_settings):
        health = await CeleryJobQueue(celery_settings).health()
        assert health.backend == "celery"
        assert health.broker_reachable is True

    async def test_a_broker_with_no_workers_is_not_healthy(self, celery_settings):
        """The quietest failure mode there is: enqueues succeed, nothing runs.

        No worker is started by this test, so `worker_count` is 0 and `healthy`
        must be False even though the broker answered.
        """
        health = await CeleryJobQueue(celery_settings).health()
        assert health.broker_reachable is True
        if health.worker_count == 0:
            assert health.healthy is False
            assert health.detail is not None
        else:
            # A developer has a worker running against the same Redis. Then the
            # opposite assertion is the meaningful one.
            assert health.healthy is True

    async def test_unreachable_broker_fails_without_raising(self, tmp_path):
        """A broker outage must become a reported outcome, never an exception.

        If this raised, the upload handler would 500 *after* the document was
        already stored and committed, leaving the user with no identifier for
        work that does exist.
        """
        settings = Settings(
            env=Environment.test,
            job_queue="celery",
            # A closed local port: the connection is refused immediately.
            # A blackholed address (192.0.2.1) would exercise the *timeout*
            # path instead, but the wait is OS-dependent and added ~90s to this
            # file. Refusal and timeout converge on the same contract here —
            # `dispatched=False` with a reason, and never an exception.
            redis_url="redis://127.0.0.1:6399/0",
            storage_root=tmp_path / "storage",
        )
        queue = CeleryJobQueue(settings)
        outcome = await queue.enqueue_document_ingest(
            job_id=uuid.uuid4(), owner_id=uuid.uuid4(), document_id=uuid.uuid4()
        )
        assert outcome.dispatched is False
        assert outcome.reason
        assert "retried" in outcome.reason

        health = await queue.health()
        assert health.broker_reachable is False
        assert health.healthy is False

    def test_factory_selects_celery(self, celery_settings):
        assert build_job_queue(celery_settings).name == "celery"
