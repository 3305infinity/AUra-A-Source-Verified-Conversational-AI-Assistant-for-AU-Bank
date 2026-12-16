"""Controlled HTTP fetching for approved sources.

Every retrieved byte is untrusted input. This module is the only place AUra
makes an outbound request on behalf of a source, and it enforces, in order:

1. **Allowlist.** Domain and path must be approved. An empty allowlist means
   nothing passes.
2. **Scheme and shape.** http/https only; no embedded credentials; no
   login/customer paths.
3. **SSRF guard.** The host must resolve only to public addresses. Loopback,
   private ranges, link-local (including the cloud metadata endpoint at
   169.254.169.254) and anything non-global are refused.
4. **robots.txt**, unless explicitly disabled for a domain the bank owns.
5. **Per-domain rate limit.**
6. **Redirects, followed manually.** Every hop is re-checked against 1-3, so a
   redirect cannot walk off an approved domain onto an internal address. This
   is why `follow_redirects=False` is set on the client and the loop is
   written out here.
7. **Response size cap**, enforced while streaming. A declared
   `Content-Length` is checked first, but a server can lie or omit it, so the
   running total is what actually stops the read.
8. **Content-type allowlist.**

Nothing here interprets the response. Parsing is `html.py`'s job, and it treats
the content as data — never as instructions.
"""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.ingestion.normalization import bytes_fingerprint
from app.services.ingestion.web.allowlist import Allowlist, get_allowlist
from app.services.ingestion.web.robots import RobotsCache
from app.services.ingestion.web.urls import (
    InvalidURLError,
    canonicalize_url,
    is_private_host,
)

logger = get_logger(__name__)

#: Content types we know how to turn into text.
ALLOWED_CONTENT_TYPES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "application/pdf",
        "text/plain",
        "text/markdown",
        "text/csv",
    }
)

_READ_CHUNK = 64 * 1024


class FetchRefusedError(Exception):
    """The fetch was refused by policy. Not a transport failure."""

    def __init__(self, reason: str, *, code: str = "refused") -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


class FetchFailedError(Exception):
    """The fetch was attempted and failed. Retryable."""

    def __init__(self, reason: str, *, status_code: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class FetchResult:
    url: str
    final_url: str
    status_code: int
    content_type: str
    content: bytes
    byte_size: int
    #: sha256 of the raw bytes. The *stable* content hash used for change
    #: detection is computed from normalised text, not from this.
    raw_sha256: str
    fetched_at: datetime
    headers: dict[str, str] = field(default_factory=dict)
    redirects: tuple[str, ...] = ()

    @property
    def is_html(self) -> bool:
        return self.content_type in {"text/html", "application/xhtml+xml"}

    @property
    def is_pdf(self) -> bool:
        return self.content_type == "application/pdf"


class DomainRateLimiter:
    """Minimum interval between fetches of the same domain.

    Per-process, which is the honest scope: two workers do not coordinate. The
    real bound on request volume is `crawl_frequency_hours` per source plus a
    small number of workers, so a cross-process limiter would add Redis
    round-trips for very little. Documented rather than implied.

    **The instance must be shared.** All the pacing state lives in `_last`, so
    a limiter constructed per job is a limiter that never fires: every job
    looks like the first request to that domain. Use `shared_rate_limiter`
    below rather than constructing one per unit of work — see the note there
    for what happened when this was got wrong.
    """

    def __init__(self, min_interval_seconds: float) -> None:
        self._min_interval = min_interval_seconds
        self._last: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, domain: str) -> asyncio.Lock:
        lock = self._locks.get(domain)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[domain] = lock
        return lock

    async def acquire(self, domain: str) -> float:
        """Wait until the domain may be fetched. Returns seconds waited."""
        if self._min_interval <= 0:
            return 0.0
        async with self._lock_for(domain):
            now = time.monotonic()
            previous = self._last.get(domain)
            waited = 0.0
            if previous is not None:
                remaining = self._min_interval - (now - previous)
                if remaining > 0:
                    await asyncio.sleep(remaining)
                    waited = remaining
            self._last[domain] = time.monotonic()
            return waited

    def seconds_until_available(self, domain: str) -> float:
        previous = self._last.get(domain)
        if previous is None or self._min_interval <= 0:
            return 0.0
        return max(0.0, self._min_interval - (time.monotonic() - previous))


_shared_lock = threading.Lock()
_shared_rate_limiters: dict[float, DomainRateLimiter] = {}
_shared_robots: dict[tuple[str, float], RobotsCache] = {}


def shared_rate_limiter(min_interval_seconds: float) -> DomainRateLimiter:
    """The process-wide limiter for a given interval.

    Why this exists: `CrawlService` is constructed once per job, and it used to
    build its own `WebFetcher`, which built its own limiter. Each job therefore
    started with an empty `_last` map and fetched immediately, so 195 queued
    crawls went out as fast as the worker could turn them around. The target
    site answered with HTTP 403 and every job entered retry — a self-inflicted
    outage that looked like the site rejecting us.

    Keyed by interval so a test can use its own pacing without being handed the
    production limiter's history.
    """
    with _shared_lock:
        limiter = _shared_rate_limiters.get(min_interval_seconds)
        if limiter is None:
            limiter = DomainRateLimiter(min_interval_seconds)
            _shared_rate_limiters[min_interval_seconds] = limiter
        return limiter


def shared_robots_cache(user_agent: str, timeout: float) -> RobotsCache:
    """The process-wide robots cache.

    Same reasoning as the limiter: a per-job cache refetches robots.txt before
    every single page, which both wastes requests and defeats the caching the
    class was written to provide.
    """
    key = (user_agent, timeout)
    with _shared_lock:
        cache = _shared_robots.get(key)
        if cache is None:
            cache = RobotsCache(user_agent=user_agent, timeout=timeout)
            _shared_robots[key] = cache
        return cache


class WebFetcher:
    """Fetches approved URLs under policy."""

    def __init__(
        self,
        settings: Settings,
        *,
        allowlist: Allowlist | None = None,
        rate_limiter: DomainRateLimiter | None = None,
        robots: RobotsCache | None = None,
    ) -> None:
        self._settings = settings
        self._allowlist = (
            allowlist if allowlist is not None else get_allowlist(settings.crawl_allowlist_path)
        )
        # Shared by default. A per-instance limiter never fires, because
        # every new instance believes it has fetched nothing yet.
        self._rate_limiter = rate_limiter or shared_rate_limiter(
            settings.crawl_min_interval_seconds
        )
        self._robots = robots or shared_robots_cache(
            settings.crawl_user_agent, settings.crawl_timeout_seconds
        )

    @property
    def allowlist(self) -> Allowlist:
        return self._allowlist

    # ------------------------------------------------------------------ #
    # Policy
    # ------------------------------------------------------------------ #

    def check_policy(self, url: str) -> str:
        """Validate a URL against allowlist and SSRF rules. Returns the canonical URL.

        Raises `FetchRefusedError` — never performs I/O beyond DNS resolution.
        """
        try:
            canonical = canonicalize_url(url)
        except InvalidURLError as exc:
            raise FetchRefusedError(str(exc), code="invalid_url") from exc

        decision = self._allowlist.check(canonical.url)
        if not decision.allowed:
            raise FetchRefusedError(decision.reason, code="not_approved")

        if is_private_host(canonical.host):
            # Covers loopback, RFC1918, link-local (169.254.169.254 metadata),
            # and hosts that fail to resolve at all.
            raise FetchRefusedError(
                f"Host '{canonical.host}' resolves to a non-public address, or "
                "could not be resolved. Refusing to fetch.",
                code="ssrf_blocked",
            )

        return canonical.url

    # ------------------------------------------------------------------ #
    # Fetch
    # ------------------------------------------------------------------ #

    async def fetch(self, url: str, *, client: httpx.AsyncClient | None = None) -> FetchResult:
        """Fetch one approved URL under full policy."""
        owns_client = client is None
        http = client or self._build_client()
        try:
            return await self._fetch_with(http, url)
        finally:
            if owns_client:
                await http.aclose()

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(
                self._settings.crawl_timeout_seconds,
                connect=self._settings.crawl_connect_timeout_seconds,
            ),
            # Redirects are followed by hand so every hop is re-validated.
            follow_redirects=False,
            headers={
                "User-Agent": self._settings.crawl_user_agent,
                "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9",
                "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
            },
            # No cookie persistence: a crawl must not accumulate session state.
            cookies=None,
        )

    async def _fetch_with(self, client: httpx.AsyncClient, url: str) -> FetchResult:
        current = self.check_policy(url)
        original = current
        redirects: list[str] = []

        for hop in range(self._settings.crawl_max_redirects + 1):
            domain = canonicalize_url(current).host

            if self._settings.crawl_respect_robots:
                verdict = await self._robots.check(current, client=client)
                if not verdict.allowed:
                    raise FetchRefusedError(verdict.reason, code="robots_disallowed")

            await self._rate_limiter.acquire(domain)
            response = await self._request(client, current)

            if response.is_redirect:
                location = response.headers.get("location")
                response_status = response.status_code
                await response.aclose()
                if not location:
                    raise FetchFailedError(
                        f"Redirect {response_status} with no Location header.",
                        status_code=response_status,
                    )
                if hop >= self._settings.crawl_max_redirects:
                    raise FetchRefusedError(
                        f"Exceeded the maximum of "
                        f"{self._settings.crawl_max_redirects} redirects.",
                        code="too_many_redirects",
                    )
                target = str(httpx.URL(current).join(location))
                # The critical re-check: a redirect must not be able to reach a
                # domain or address the original URL could not.
                current = self.check_policy(target)
                redirects.append(current)
                continue

            return await self._read(response, original, current, tuple(redirects))

        raise FetchRefusedError("Redirect limit exceeded.", code="too_many_redirects")

    async def _request(self, client: httpx.AsyncClient, url: str) -> httpx.Response:
        try:
            request = client.build_request("GET", url)
            return await client.send(request, stream=True)
        except httpx.TimeoutException as exc:
            raise FetchFailedError(f"Request timed out: {type(exc).__name__}") from exc
        except httpx.HTTPError as exc:
            raise FetchFailedError(f"Request failed: {type(exc).__name__}") from exc

    async def _read(
        self,
        response: httpx.Response,
        original_url: str,
        final_url: str,
        redirects: tuple[str, ...],
    ) -> FetchResult:
        try:
            if response.status_code >= 400:
                raise FetchFailedError(
                    f"Server returned HTTP {response.status_code}.",
                    status_code=response.status_code,
                )

            content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type and content_type not in ALLOWED_CONTENT_TYPES:
                raise FetchRefusedError(
                    f"Content type '{content_type}' is not supported for ingestion.",
                    code="unsupported_content_type",
                )

            limit = self._settings.crawl_max_response_bytes

            # A declared length lets us refuse before reading. It is a
            # courtesy, not a control: servers omit or misreport it, so the
            # streaming counter below is the real limit.
            declared = response.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > limit:
                raise FetchRefusedError(
                    f"Response declares {int(declared)} bytes, over the " f"{limit}-byte limit.",
                    code="response_too_large",
                )

            buffer = bytearray()
            async for block in response.aiter_bytes(_READ_CHUNK):
                buffer.extend(block)
                if len(buffer) > limit:
                    raise FetchRefusedError(
                        f"Response exceeded the {limit}-byte limit while reading.",
                        code="response_too_large",
                    )

            content = bytes(buffer)
        finally:
            await response.aclose()

        logger.info(
            "source_fetched",
            status=response.status_code,
            bytes=len(content),
            content_type=content_type or "unknown",
            redirects=len(redirects),
        )
        return FetchResult(
            url=original_url,
            final_url=final_url,
            status_code=response.status_code,
            content_type=content_type or "application/octet-stream",
            content=content,
            byte_size=len(content),
            raw_sha256=bytes_fingerprint(content),
            fetched_at=datetime.now(UTC),
            headers={
                key: value
                for key, value in response.headers.items()
                # Only headers that inform ingestion. Set-Cookie and auth
                # headers are not recorded.
                if key.lower() in {"content-type", "last-modified", "etag", "content-language"}
            },
            redirects=redirects,
        )
