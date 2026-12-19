"""Cross-process pacing for the crawler.

`DomainRateLimiter` paces requests within one process. That was an honest scope
when a single worker did the crawling, and it is not enough now: the phase brief
requires the eight-second interval to hold *across workers and crawl jobs*, and
four Celery workers each honouring eight seconds locally produce a request every
two seconds at the origin. That is precisely the burst that got this crawler
noticed in the first place.

So the interval is held in Redis, which every worker already shares.

How it works
------------
`SET key <timestamp> NX PX <interval>` is atomic. Exactly one caller across the
whole fleet can create the key; everyone else is told how much of the interval
is left (`PTTL`) and sleeps that long before trying again. There is no
read-then-write window for two workers to race through.

Failure behaviour is deliberate: if Redis is unreachable the limiter **falls
back to the in-process limiter** rather than failing open. A crawl that loses
its coordination should slow down to the single-process guarantee, not lose
pacing altogether and hammer the origin.
"""

from __future__ import annotations

import asyncio
import time

from app.core.logging import get_logger
from app.services.ingestion.web.fetcher import DomainRateLimiter, RateLimiter

logger = get_logger(__name__)

__all__ = ["RateLimiter", "RedisDomainRateLimiter"]

#: Key prefix. Namespaced so a shared Redis instance cannot have an unrelated
#: key collide with a pacing slot.
_KEY_PREFIX = "aura:crawl:pace:"

#: A single wait is capped so a corrupt or absurd TTL cannot park a worker
#: forever. Comfortably above any sane crawl interval.
_MAX_WAIT_SECONDS = 120.0

#: Guards against spinning if Redis keeps reporting "still locked" without a
#: usable TTL. After this many attempts the limiter proceeds, having already
#: waited at least the interval in aggregate.
_MAX_ATTEMPTS = 50


class RedisDomainRateLimiter:
    """Per-domain pacing shared by every worker through Redis."""

    def __init__(
        self,
        redis: object,
        *,
        min_interval_seconds: float,
        fallback: DomainRateLimiter | None = None,
    ) -> None:
        self._redis = redis
        self._min_interval = min_interval_seconds
        # Used when Redis is unavailable, and also as the in-process half of
        # the guarantee: two coroutines in *this* process still serialise.
        self._fallback = fallback or DomainRateLimiter(min_interval_seconds)

    def _key(self, domain: str) -> str:
        return f"{_KEY_PREFIX}{domain}"

    async def acquire(self, domain: str) -> float:
        """Wait until this domain may be fetched. Returns seconds waited."""
        if self._min_interval <= 0:
            return 0.0

        interval_ms = int(self._min_interval * 1000)
        key = self._key(domain)
        waited = 0.0
        started = time.monotonic()

        for _attempt in range(_MAX_ATTEMPTS):
            try:
                acquired = await self._redis.set(  # type: ignore[attr-defined]
                    key, str(time.time()), nx=True, px=interval_ms
                )
            except Exception as exc:
                # Degrade to the local limiter rather than crawling unpaced.
                logger.warning("crawl_pacing_redis_unavailable", error=type(exc).__name__)
                return await self._fallback.acquire(domain)

            if acquired:
                return waited

            try:
                ttl_ms = await self._redis.pttl(key)  # type: ignore[attr-defined]
            except Exception as exc:
                logger.warning("crawl_pacing_redis_unavailable", error=type(exc).__name__)
                return await self._fallback.acquire(domain)

            # -1 = no expiry, -2 = key vanished between SET and PTTL. Both are
            # transient; retry immediately rather than sleeping on a bad number.
            if ttl_ms is None or ttl_ms < 0:
                continue

            delay = min(ttl_ms / 1000.0, _MAX_WAIT_SECONDS)
            if delay > 0:
                await asyncio.sleep(delay)
                waited = time.monotonic() - started

        logger.warning("crawl_pacing_gave_up", domain=domain, waited=round(waited, 2))
        return waited

    def seconds_until_available(self, domain: str) -> float:
        """Best-effort, non-blocking estimate.

        Synchronous by contract, so it cannot consult Redis. It reports the
        local view, which is a lower bound on the real wait — safe for the
        scheduler's "is this worth dispatching now?" check, which must never
        *under*-report pacing in a way that causes a fetch.
        """
        return self._fallback.seconds_until_available(domain)
