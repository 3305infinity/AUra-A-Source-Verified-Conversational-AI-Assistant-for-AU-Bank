"""Token-bucket rate limiting for the public widget boundary.

Scope, stated plainly
---------------------
Request V recorded "rate limiting is unimplemented" as an outstanding
operational risk, and Request X §12 requires that the widget must not amplify
it. This module closes the gap **for the public widget boundary only**.

The first-party API is still bounded by nothing but authentication. Do not read
this module, or any figure derived from it, as abuse protection for
`/api/v1/conversations`, `/api/v1/answers` or anything else. That remains open
and is still listed as an outstanding risk in `docs/security-model.md`.

Why a token bucket
------------------
A fixed window lets a caller spend the whole allowance in the last instant of
one window and again in the first instant of the next, so the real worst case
is double the configured rate at the boundary. A token bucket refills
continuously; a burst costs capacity that is only repaid over time.

Why the default backend is in-memory
------------------------------------
`memory` is per-process. With four workers, a limit of 10/min is really up to
40/min across the deployment — an undercount of the restriction, never an
overcount, so it cannot refuse traffic it should have allowed.

`redis` shares one counter. It is correct across workers and is what a real
deployment should use, but it introduces a dependency on the request path. The
failure policy for that is **fail open**, which is a deliberate and arguable
choice: a Redis outage then removes rate limiting rather than taking down the
assistant. It is the right trade for an information assistant that cannot move
money, and it would be the wrong trade for an endpoint that could. It is
logged at warning level every time it happens, because silent degradation of a
control is how a control stops existing.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Protocol

from app.core.logging import get_logger

logger = get_logger(__name__)

__all__ = ["Decision", "MemoryRateLimiter", "RateLimiter", "RedisRateLimiter", "build_limiter"]


@dataclass(frozen=True, slots=True)
class Decision:
    """The outcome of one rate-limit check."""

    allowed: bool
    #: Whole seconds a client should wait before retrying. Always >= 1 when
    #: refused, because `Retry-After: 0` invites an immediate retry.
    retry_after: int
    #: Configured ceiling, echoed for the response headers.
    limit: int
    #: Whole tokens left. Floor, not round: reporting 1 remaining when 0.6 is
    #: left would promise a request that will be refused.
    remaining: int


class RateLimiter(Protocol):
    async def check(self, key: str, *, limit: int, window_seconds: int = 60) -> Decision: ...


class MemoryRateLimiter:
    """Per-process token buckets in a dict, with lazy eviction.

    Buckets are refilled on read rather than by a timer, so an idle key costs
    nothing until it is touched again. Expired keys are swept on write once the
    dict grows past `max_keys`, which bounds memory without a background task.
    """

    __slots__ = ("_buckets", "_lock", "_max_keys")

    def __init__(self, max_keys: int = 10_000) -> None:
        # key -> (tokens, last_refill_monotonic)
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = asyncio.Lock()
        self._max_keys = max_keys

    async def check(self, key: str, *, limit: int, window_seconds: int = 60) -> Decision:
        rate = limit / window_seconds
        now = time.monotonic()

        async with self._lock:
            tokens, last = self._buckets.get(key, (float(limit), now))
            tokens = min(float(limit), tokens + (now - last) * rate)

            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                allowed, retry_after = True, 0
                remaining = int(tokens - 1.0)
            else:
                self._buckets[key] = (tokens, now)
                allowed = False
                # Time until one whole token exists again.
                retry_after = max(1, int((1.0 - tokens) / rate) + 1)
                remaining = 0

            if len(self._buckets) > self._max_keys:
                self._evict(now, window_seconds)

        return Decision(allowed=allowed, retry_after=retry_after, limit=limit, remaining=remaining)

    def _evict(self, now: float, window_seconds: int) -> None:
        """Drop buckets that have had time to refill completely.

        A full bucket is indistinguishable from an absent one, so forgetting it
        loses no information and cannot accidentally grant extra allowance.
        Called under the lock.
        """
        cutoff = now - window_seconds
        stale = [key for key, (_, last) in self._buckets.items() if last < cutoff]
        for key in stale:
            del self._buckets[key]
        if not stale:
            # Everything is live. Drop the oldest half rather than grow without
            # bound; those clients get a fresh allowance, which is the safe
            # direction under memory pressure.
            ordered = sorted(self._buckets.items(), key=lambda item: item[1][1])
            for key, _ in ordered[: len(ordered) // 2]:
                del self._buckets[key]


class RedisRateLimiter:
    """Token bucket shared across workers, evaluated server-side in Lua.

    The whole read-modify-write runs inside Redis as one script, so two workers
    checking the same key at the same moment cannot both read "1 token left"
    and both spend it.
    """

    # KEYS[1] = bucket key, ARGV = limit, window, now_ms
    _SCRIPT = """
    local limit = tonumber(ARGV[1])
    local window = tonumber(ARGV[2])
    local now = tonumber(ARGV[3])
    local rate = limit / (window * 1000.0)

    local data = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
    local tokens = tonumber(data[1])
    local ts = tonumber(data[2])
    if tokens == nil then
      tokens = limit
      ts = now
    end

    tokens = math.min(limit, tokens + (now - ts) * rate)

    local allowed = 0
    if tokens >= 1.0 then
      tokens = tokens - 1.0
      allowed = 1
    end

    redis.call('HMSET', KEYS[1], 'tokens', tokens, 'ts', now)
    redis.call('PEXPIRE', KEYS[1], window * 2000)
    return {allowed, tostring(tokens)}
    """

    __slots__ = ("_client", "_fallback", "_script")

    async def aclose(self) -> None:
        """Release the connection pool. Called from the application lifespan.

        Named to match redis-py's own `aclose`, so the lifespan can look for
        the method rather than know which limiter it holds.
        """
        closer = getattr(self._client, "aclose", None)
        if callable(closer):
            await closer()

    def __init__(self, client: object, fallback: MemoryRateLimiter | None = None) -> None:
        self._client = client
        self._script: object | None = None
        # Used when Redis is unreachable, so a degraded limiter is still a
        # limiter rather than nothing at all.
        self._fallback = fallback or MemoryRateLimiter()

    async def check(self, key: str, *, limit: int, window_seconds: int = 60) -> Decision:
        try:
            if self._script is None:
                self._script = self._client.register_script(self._SCRIPT)  # type: ignore[attr-defined]
            allowed_raw, tokens_raw = await self._script(  # type: ignore[operator]
                keys=[f"aura:rl:{key}"],
                args=[limit, window_seconds, int(time.time() * 1000)],
            )
        except Exception as exc:
            # Fail open to the in-process limiter. Logged every time: a control
            # that quietly stops working is worse than one that is absent,
            # because the dashboard still implies it is there.
            logger.warning("rate_limit_backend_unavailable", error_type=type(exc).__name__)
            return await self._fallback.check(key, limit=limit, window_seconds=window_seconds)

        tokens = float(tokens_raw)
        allowed = bool(int(allowed_raw))
        rate = limit / window_seconds
        return Decision(
            allowed=allowed,
            retry_after=0 if allowed else max(1, int((1.0 - tokens) / rate) + 1),
            limit=limit,
            remaining=max(0, int(tokens)),
        )


class NullRateLimiter:
    """Allows everything. Only reachable with `rate_limit_enabled=false`.

    Exists so that disabling the limiter is one explicit object rather than a
    scattering of `if settings.rate_limit_enabled` branches at every call site,
    each of which is a chance to forget one.
    """

    async def check(self, key: str, *, limit: int, window_seconds: int = 60) -> Decision:
        return Decision(allowed=True, retry_after=0, limit=limit, remaining=limit)


def build_limiter(settings: object, redis_client: object | None = None) -> RateLimiter:
    """Choose a limiter from settings. Called once, at application startup."""
    if not getattr(settings, "rate_limit_enabled", True):
        logger.warning("rate_limit_disabled", detail="No request-rate ceiling is in force.")
        return NullRateLimiter()

    if getattr(settings, "rate_limit_backend", "memory") == "redis" and redis_client is not None:
        return RedisRateLimiter(redis_client)

    return MemoryRateLimiter()
