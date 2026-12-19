"""The shared rate limiter, against a real Redis.

Why these exist
---------------
`RedisRateLimiter` was written in Request X and never used. `main.py` passed
`redis_client=None` unconditionally, so `AURA_RATE_LIMIT_BACKEND=redis`
selected the in-process limiter and said nothing: the setting existed, the
class existed, and nothing connected them. On one container that is invisible.
On two it doubles the ceiling that the public widget boundary is relying on.

Request Y deploys this behind a public edge, so the limiter has to be the
thing it claims to be. These tests run against the Redis in
`docker-compose.yml` and are skipped -- loudly -- when it is absent, because a
distributed limiter that was never exercised distributed is not evidence.

What is deliberately not here: a test that the limiter is fast, or one that
re-asserts the token-bucket arithmetic already covered by the in-process
tests. The only thing Redis adds is *sharing*, so that is what is tested.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest

from app.core.ratelimit import MemoryRateLimiter, RedisRateLimiter, build_limiter

REDIS_URL = os.getenv("AURA_REDIS_URL", "redis://localhost:6380/0")


def _redis_reachable(url: str) -> bool:
    try:
        import redis

        redis.Redis.from_url(url, socket_connect_timeout=1).ping()
    except Exception:
        return False
    return True


requires_redis = pytest.mark.skipif(
    not _redis_reachable(REDIS_URL),
    reason=(
        f"Redis is not reachable at {REDIS_URL}. Start it with "
        "`docker compose up -d redis`. The SHARED rate limiter is NOT "
        "verified without it, and the deployment relies on it being shared."
    ),
)

pytestmark = [pytest.mark.redis, requires_redis]


@pytest.fixture
async def client():  # type: ignore[no-untyped-def]
    from redis import asyncio as aioredis

    connection = aioredis.from_url(REDIS_URL, socket_connect_timeout=2)
    try:
        yield connection
    finally:
        await connection.aclose()


@pytest.fixture
def key() -> str:
    """A fresh bucket per test. Shared state is the point; leakage is not."""
    return f"test-{uuid.uuid4().hex}"


class TestTheLimitIsSharedNotPerProcess:
    async def test_two_limiters_on_one_key_spend_one_budget(self, client, key) -> None:  # type: ignore[no-untyped-def]
        """The property the whole design rests on.

        Two `RedisRateLimiter` objects stand in for two containers. Against
        the in-process limiter this test would pass twice over -- each would
        allow the full budget -- which is exactly the failure it exists to
        catch.
        """
        one = RedisRateLimiter(client)
        two = RedisRateLimiter(client)

        allowed = 0
        for index in range(10):
            limiter = one if index % 2 == 0 else two
            decision = await limiter.check(key, limit=5, window_seconds=60)
            allowed += int(decision.allowed)

        assert allowed == 5, f"two limiters allowed {allowed} of a shared budget of 5"

    async def test_an_in_process_limiter_does_not_share(self, key) -> None:  # type: ignore[no-untyped-def]
        """The contrast, stated rather than implied.

        This is what the deployment would silently get if the Redis client
        were not wired in, and it is why the startup log pings before it
        reports a backend.
        """
        one = MemoryRateLimiter()
        two = MemoryRateLimiter()

        allowed = 0
        for index in range(10):
            limiter = one if index % 2 == 0 else two
            allowed += int((await limiter.check(key, limit=5, window_seconds=60)).allowed)

        assert allowed == 10

    async def test_concurrent_checks_do_not_overspend(self, client, key) -> None:  # type: ignore[no-untyped-def]
        """The race the Lua script exists to prevent.

        Twenty simultaneous checks against a budget of 5. A read-modify-write
        in Python would let several of them read "1 token left" at once.
        """
        limiters = [RedisRateLimiter(client) for _ in range(4)]

        decisions = await asyncio.gather(
            *(limiters[i % 4].check(key, limit=5, window_seconds=60) for i in range(20))
        )

        assert sum(d.allowed for d in decisions) == 5


class TestDegradationIsVisible:
    async def test_an_unreachable_redis_falls_back_rather_than_failing(self, key) -> None:  # type: ignore[no-untyped-def]
        """A broken limiter must still limit something.

        Failing open to *nothing* would turn a Redis outage into an unbounded
        public endpoint. Failing open to the in-process limiter keeps a
        ceiling per container, which is weaker but not absent.
        """
        from redis import asyncio as aioredis

        dead = aioredis.from_url("redis://127.0.0.1:6399/0", socket_connect_timeout=1)
        limiter = RedisRateLimiter(dead)

        decisions = [await limiter.check(key, limit=3, window_seconds=60) for _ in range(6)]

        assert sum(d.allowed for d in decisions) == 3
        await dead.aclose()


class TestTheApplicationActuallySelectsIt:
    async def test_the_lifespan_builds_a_redis_limiter_when_configured(  # type: ignore[no-untyped-def]
        self, test_settings
    ) -> None:
        """End to end through the real startup helper.

        This is the test that would have failed before Request Y: the helper
        did not exist and `build_limiter` was always handed `None`.
        """
        from app.main import _rate_limit_redis

        settings = test_settings.model_copy(
            update={
                "rate_limit_backend": "redis",
                "rate_limit_enabled": True,
                "redis_url": REDIS_URL,
            }
        )

        connection = await _rate_limit_redis(settings)
        assert connection is not None

        limiter = build_limiter(settings, redis_client=connection)
        assert isinstance(limiter, RedisRateLimiter)

        await limiter.aclose()

    async def test_an_unreachable_redis_is_reported_not_pretended(  # type: ignore[no-untyped-def]
        self, test_settings
    ) -> None:
        """`rate_limiter_ready` must not name a backend that is not there."""
        from app.main import _rate_limit_redis

        settings = test_settings.model_copy(
            update={
                "rate_limit_backend": "redis",
                "rate_limit_enabled": True,
                "redis_url": "redis://127.0.0.1:6399/0",
            }
        )

        assert await _rate_limit_redis(settings) is None
        assert isinstance(build_limiter(settings, redis_client=None), MemoryRateLimiter)

    async def test_the_memory_backend_does_not_connect_to_anything(  # type: ignore[no-untyped-def]
        self, test_settings
    ) -> None:
        """No client is built at all, so a missing Redis costs no startup time."""
        from app.main import _rate_limit_redis

        settings = test_settings.model_copy(update={"rate_limit_backend": "memory"})

        assert await _rate_limit_redis(settings) is None


class TestTheLifespanWiresIt:
    """The call site, not the helper.

    Everything above tests `_rate_limit_redis` directly, which would still
    pass if `lifespan` went back to `build_limiter(settings, redis_client=None)`
    -- the exact bug being fixed. This asserts on the limiter the running
    application actually holds.
    """

    async def test_a_running_app_holds_a_shared_limiter(  # type: ignore[no-untyped-def]
        self, app_client_factory, test_settings
    ) -> None:
        settings = test_settings.model_copy(
            update={
                "rate_limit_backend": "redis",
                "rate_limit_enabled": True,
                "redis_url": REDIS_URL,
            }
        )

        async with app_client_factory(settings=settings) as client:
            app = client._transport.app

            assert isinstance(app.state.rate_limiter, RedisRateLimiter), (
                "the application is configured for a shared limiter but built "
                f"a {type(app.state.rate_limiter).__name__}"
            )

    async def test_the_default_app_is_unaffected(  # type: ignore[no-untyped-def]
        self, app_client_factory, test_settings
    ) -> None:
        """The memory default must not start depending on Redis."""
        async with app_client_factory(settings=test_settings) as client:
            app = client._transport.app

            assert isinstance(app.state.rate_limiter, MemoryRateLimiter)
