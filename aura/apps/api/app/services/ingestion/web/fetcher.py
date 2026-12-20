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
import ipaddress
import json
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Protocol

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.ingestion.normalization import bytes_fingerprint
from app.services.ingestion.web.allowlist import Allowlist, get_allowlist
from app.services.ingestion.web.robots import RobotsCache
from app.services.ingestion.web.urls import (
    InvalidURLError,
    canonicalize_url,
    is_blocked_address,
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
    """The fetch was attempted and failed.

    `retryable` exists because "the server is busy" and "the server has told us
    we may not have this" are not the same event, and treating them alike is
    how a crawler turns a 403 into a hammering loop. See `classify_status`.

    `retry_after` carries the server's own `Retry-After` when it sent one. We
    honour it rather than substituting our own backoff: a 429 is the site
    telling us its terms, and the only correct response is to obey.
    """

    def __init__(
        self,
        reason: str,
        *,
        status_code: int | None = None,
        retryable: bool = True,
        retry_after: float | None = None,
        code: str = "failed",
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code
        self.retryable = retryable
        self.retry_after = retry_after
        self.code = code


class FetchBlockedError(FetchFailedError):
    """The server refused us: 401, 403, or a bot-control challenge.

    Deliberately **not retryable**. AU Bank's edge returns 403 to this client
    while returning 200 to a browser, which is a bot control. Retrying it,
    rotating a user agent or matching another client's TLS fingerprint would
    all be ways of defeating that control, and all are out of bounds. The only
    thing this error is for is being *recorded* — so the coverage gap it
    creates is visible rather than disguised as a transient failure.
    """

    def __init__(self, reason: str, *, status_code: int, code: str = "access_denied") -> None:
        super().__init__(reason, status_code=status_code, retryable=False, code=code)


class FetchGoneError(FetchFailedError):
    """404 or 410. The page is not there, and asking again will not change it."""

    def __init__(self, reason: str, *, status_code: int) -> None:
        super().__init__(reason, status_code=status_code, retryable=False, code="gone")


class FetchNotModifiedError(Exception):
    """The server answered 304: what we already hold is current.

    This is a **success**, not a failure, and it is an exception only so that it
    cannot be mistaken for content. A 304 carries no body; if it were returned
    as an ordinary `FetchResult` the caller would see zero bytes and could
    reasonably conclude the page had been emptied, re-extract nothing from it
    and retire every chunk the document owns. Raising makes the unchanged case
    impossible to handle by accident.
    """

    def __init__(self, url: str, *, validators: ConditionalValidators) -> None:
        super().__init__(f"Not modified: {url}")
        self.url = url
        self.validators = validators


@dataclass(frozen=True, slots=True)
class ConditionalValidators:
    """What a previous fetch learned, replayed to ask "has this changed?".

    Both fields are advisory and either may be absent. They are sent as
    `If-None-Match` and `If-Modified-Since`; a server that honours neither
    simply answers 200 and we fall back to hashing the body, exactly as before.
    """

    etag: str | None = None
    last_modified: str | None = None

    def __bool__(self) -> bool:
        return bool(self.etag or self.last_modified)

    def as_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.etag:
            headers["If-None-Match"] = self.etag
        if self.last_modified:
            headers["If-Modified-Since"] = self.last_modified
        return headers

    @classmethod
    def from_headers(cls, headers: dict[str, str] | None) -> ConditionalValidators:
        source = headers or {}
        lowered = {key.lower(): value for key, value in source.items()}
        return cls(etag=lowered.get("etag"), last_modified=lowered.get("last-modified"))


#: Headers configuration may never set. `User-Agent` is how AUra identifies
#: itself to a site owner and `Cookie` is session state the crawler is built
#: not to carry; a setting that could override either is a setting for
#: pretending to be something else.
_PROTECTED_HEADERS = frozenset({"user-agent", "cookie"})


def parse_extra_headers(raw: str | None) -> dict[str, str]:
    """Parse the configured extra request headers.

    Returns an empty mapping for anything malformed rather than raising: a
    typo in an operator's environment should cost the crawl its optional
    header, not the whole run.

    **No value from this setting is ever logged.** The values are the reason
    the setting exists — an issued token — so the warnings below name the
    rejected key and nothing else.
    """
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        logger.warning("crawl.extra_headers.unparsable", reason="not valid JSON")
        return {}
    if not isinstance(parsed, dict):
        logger.warning("crawl.extra_headers.unparsable", reason="not a JSON object")
        return {}

    headers: dict[str, str] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not isinstance(value, str):
            logger.warning("crawl.extra_headers.rejected", reason="non-string entry")
            continue
        name = key.strip()
        if not name:
            continue
        if name.lower() in _PROTECTED_HEADERS:
            logger.warning("crawl.extra_headers.rejected", header=name, reason="protected")
            continue
        # A newline in a header value is request splitting, not a header.
        if "\n" in value or "\r" in value or "\n" in name or "\r" in name:
            logger.warning("crawl.extra_headers.rejected", header=name, reason="illegal newline")
            continue
        headers[name] = value
    if headers:
        logger.info("crawl.extra_headers.loaded", headers=sorted(headers))
    return headers


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Seconds to wait, from a `Retry-After` header.

    The header has two legal forms — delta-seconds and an HTTP-date — and real
    servers send both. A date in the past yields 0.0, not a negative wait.
    Anything unparseable yields None so the caller uses its own backoff rather
    than treating a malformed header as "retry immediately".
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if text.isdigit():
        return float(text)
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    reference = now or datetime.now(UTC)
    return max(0.0, (when - reference).total_seconds())


def classify_status(status_code: int, *, retry_after: str | None = None) -> FetchFailedError:
    """Turn an error status into the specific error it actually is.

    Before this existed, every status >= 400 became one generic retryable
    failure, so `refresh.py` could note that "403 and connection reset are the
    same shape of failure". They are not. A connection reset is worth retrying;
    a 403 is the site declining, and retrying it is the beginning of evasion.
    """
    if status_code in (401, 403):
        return FetchBlockedError(
            f"Server refused the request with HTTP {status_code}. "
            "Recorded as an access limitation; not retried.",
            status_code=status_code,
        )
    if status_code in (404, 410):
        return FetchGoneError(
            f"Server returned HTTP {status_code}; the document is not available.",
            status_code=status_code,
        )
    if status_code == 429:
        wait = parse_retry_after(retry_after)
        return FetchFailedError(
            "Server returned HTTP 429; rate limited."
            + (f" Retry-After: {wait:.0f}s." if wait is not None else ""),
            status_code=429,
            retryable=True,
            retry_after=wait,
            code="rate_limited",
        )
    if status_code >= 500:
        return FetchFailedError(
            f"Server returned HTTP {status_code}.",
            status_code=status_code,
            retryable=True,
            code="server_error",
        )
    return FetchFailedError(
        f"Server returned HTTP {status_code}.",
        status_code=status_code,
        retryable=False,
        code="client_error",
    )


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


class RateLimiter(Protocol):
    """What `WebFetcher` needs from a pacing implementation.

    Stated as a protocol so the Redis-backed limiter in `pacing.py` can be
    substituted without that module and this one importing each other. The
    in-process `DomainRateLimiter` below satisfies it.
    """

    async def acquire(self, domain: str) -> float:
        """Wait until `domain` may be fetched; return the seconds waited."""
        ...

    def seconds_until_available(self, domain: str) -> float:
        """Non-blocking estimate of the remaining wait."""
        ...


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
        rate_limiter: RateLimiter | None = None,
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

    async def fetch(
        self,
        url: str,
        *,
        client: httpx.AsyncClient | None = None,
        validators: ConditionalValidators | None = None,
    ) -> FetchResult:
        """Fetch one approved URL under full policy.

        Pass `validators` from the last successful fetch to make this a
        conditional request. If the server answers 304 this raises
        `FetchNotModifiedError` and no body is transferred.
        """
        owns_client = client is None
        http = client or self._build_client()
        try:
            return await self._fetch_with(http, url, validators=validators)
        finally:
            if owns_client:
                await http.aclose()

    def _build_client(self) -> httpx.AsyncClient:
        headers = {
            "User-Agent": self._settings.crawl_user_agent,
            "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9",
            "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
        }
        headers.update(parse_extra_headers(self._settings.crawl_extra_headers_json))
        return httpx.AsyncClient(
            timeout=httpx.Timeout(
                self._settings.crawl_timeout_seconds,
                connect=self._settings.crawl_connect_timeout_seconds,
            ),
            # Negotiated, not forced: httpx falls back to HTTP/1.1 when the
            # server does not offer h2 over ALPN. Enabled because sending
            # HTTP/1.1 to a modern CDN is itself an oddity worth not having.
            http2=True,
            # Redirects are followed by hand so every hop is re-validated.
            follow_redirects=False,
            headers=headers,
            # No cookie persistence: a crawl must not accumulate session state.
            cookies=None,
        )

    async def _fetch_with(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        validators: ConditionalValidators | None = None,
    ) -> FetchResult:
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
            # Validators describe the body we hold for `original`. After a
            # redirect we are asking a different URL about a different body, so
            # they are sent on the first hop only.
            response = await self._request(
                client, current, validators=validators if not redirects else None
            )

            if response.status_code == 304:
                await response.aclose()
                raise FetchNotModifiedError(
                    original, validators=validators or ConditionalValidators()
                )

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

    async def _request(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        validators: ConditionalValidators | None = None,
    ) -> httpx.Response:
        try:
            headers = validators.as_headers() if validators else None
            request = client.build_request("GET", url, headers=headers)
            response = await client.send(request, stream=True)
        except httpx.TimeoutException as exc:
            raise FetchFailedError(f"Request timed out: {type(exc).__name__}") from exc
        except httpx.HTTPError as exc:
            raise FetchFailedError(f"Request failed: {type(exc).__name__}") from exc

        await self._verify_peer(response)
        return response

    async def _verify_peer(self, response: httpx.Response) -> None:
        """Check the address we actually connected to, not the one we resolved.

        `check_policy` resolves the hostname and rejects private addresses.
        httpx then resolves it *again* when it opens the socket. Those are two
        independent lookups, and an attacker who controls DNS for the hostname
        can answer the first with a public address and the second with
        127.0.0.1 or 169.254.169.254. That is DNS rebinding, and a pre-flight
        check alone cannot see it — by construction it looks at a different
        answer from the one the kernel used.

        So the connected peer is validated here, before a single byte of the
        body is read or a redirect is followed. The response is closed and the
        fetch refused if it is not a public address.

        **Residual, stated rather than glossed.** The request has already been
        sent by the time this runs, so a rebinding attacker still gets one
        credential-free GET to an internal address; what they do not get is
        the response, or anything downstream parsing it. Closing that last gap
        needs a resolver that hands the validated IP to the socket (connect by
        address, carry the hostname in SNI and `Host`), which is a larger
        change to a working crawler than the remaining risk justifies today.
        It is recorded in docs/security-model.md as the next step.

        The host allowlist runs before any of this, so reaching this check at
        all already requires DNS control over an approved AU Bank domain.
        """
        stream = response.extensions.get("network_stream")
        if stream is None:
            # No socket to inspect. This is a mock or ASGI transport in a
            # test, where there is no network and therefore nothing to rebind
            # to. Not treated as a failure, because failing closed here would
            # only break transports that cannot be attacked.
            return

        try:
            peer = stream.get_extra_info("server_addr")
        except Exception:  # transport-specific; the absence of a peer is not fatal
            return

        if not peer:
            return

        address = peer[0] if isinstance(peer, tuple | list) else peer
        try:
            parsed = ipaddress.ip_address(str(address).strip("[]"))
        except ValueError:
            return

        if is_blocked_address(parsed):
            await response.aclose()
            logger.warning(
                "crawl_peer_address_blocked",
                # The address class, not the address: enough to diagnose,
                # nothing an attacker learns from a log they can read.
                address_kind="loopback"
                if parsed.is_loopback
                else "link_local"
                if parsed.is_link_local
                else "private"
                if parsed.is_private
                else "non_global",
            )
            raise FetchRefusedError(
                "The host resolved to a non-public address at connection time. "
                "Refusing to read the response.",
                code="ssrf_blocked_peer",
            )

    async def _read(
        self,
        response: httpx.Response,
        original_url: str,
        final_url: str,
        redirects: tuple[str, ...],
    ) -> FetchResult:
        try:
            if response.status_code >= 400:
                # Not one generic failure: a 403 must be recorded and left
                # alone, a 404 must not be retried, and a 429 must be obeyed
                # on the server's terms rather than ours.
                raise classify_status(
                    response.status_code,
                    retry_after=response.headers.get("retry-after"),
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
