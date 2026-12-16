"""robots.txt fetching and evaluation.

Uses Python's `urllib.robotparser` rather than a hand-rolled matcher: the
precedence rules (longest-match wins, `Allow` over `Disallow` at equal length,
wildcard handling) are fiddly and getting them wrong means either crawling what
we were asked not to, or refusing content we are welcome to.

Failure policy is deliberately asymmetric:

* `robots.txt` **absent** (404) → allowed. That is the standard's meaning.
* `robots.txt` **unreachable** (timeout, 5xx, DNS failure) → **refused**. We
  cannot read the site's wishes, so we do not proceed. Treating an unreachable
  robots.txt as permission is how crawlers end up hammering a site that is
  already struggling.

Entries are cached per-origin with a TTL so one robots.txt is not re-fetched
for every page on a domain.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.core.logging import get_logger

logger = get_logger(__name__)

#: How long a robots.txt verdict is reused. Long enough to matter for a crawl
#: of many pages, short enough that a site operator's change is honoured the
#: same day.
ROBOTS_TTL_SECONDS = 3600.0

#: A robots.txt larger than this is not a robots.txt.
MAX_ROBOTS_BYTES = 512 * 1024


@dataclass(frozen=True, slots=True)
class RobotsVerdict:
    allowed: bool
    reason: str
    crawl_delay: float | None = None
    checked: bool = True


@dataclass
class _CachedRobots:
    parser: RobotFileParser | None
    fetched_at: float
    reachable: bool
    missing: bool


class RobotsCache:
    """Per-origin robots.txt cache."""

    def __init__(self, *, user_agent: str, timeout: float = 10.0) -> None:
        self._user_agent = user_agent
        self._timeout = timeout
        self._entries: dict[str, _CachedRobots] = {}

    @staticmethod
    def origin_of(url: str) -> str:
        parts = urlsplit(url)
        return urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))

    async def check(self, url: str, *, client: httpx.AsyncClient) -> RobotsVerdict:
        """Whether `url` may be fetched according to its site's robots.txt."""
        robots_url = self.origin_of(url)
        entry = self._entries.get(robots_url)
        now = time.monotonic()

        if entry is None or now - entry.fetched_at > ROBOTS_TTL_SECONDS:
            entry = await self._fetch(robots_url, client)
            self._entries[robots_url] = entry

        if entry.missing:
            return RobotsVerdict(allowed=True, reason="No robots.txt; crawling is permitted.")

        if not entry.reachable or entry.parser is None:
            # Fail closed. An unreadable robots.txt is not consent.
            return RobotsVerdict(
                allowed=False,
                reason=(
                    "robots.txt could not be retrieved, so permission to crawl "
                    "cannot be established. Refusing rather than assuming."
                ),
            )

        allowed = entry.parser.can_fetch(self._user_agent, url)
        delay = entry.parser.crawl_delay(self._user_agent)
        return RobotsVerdict(
            allowed=allowed,
            reason="Permitted by robots.txt." if allowed else "Disallowed by robots.txt.",
            crawl_delay=float(delay) if delay is not None else None,
        )

    async def _fetch(self, robots_url: str, client: httpx.AsyncClient) -> _CachedRobots:
        now = time.monotonic()
        try:
            response = await client.get(robots_url, timeout=self._timeout, follow_redirects=True)
        except Exception as exc:
            logger.warning("robots_fetch_failed", origin=robots_url, error_type=type(exc).__name__)
            return _CachedRobots(None, now, reachable=False, missing=False)

        if response.status_code in (401, 403):
            # An access-controlled robots.txt means the whole site is off
            # limits, per the robots standard.
            return _CachedRobots(None, now, reachable=True, missing=False)

        if response.status_code == 404:
            return _CachedRobots(None, now, reachable=True, missing=True)

        if response.status_code >= 400:
            return _CachedRobots(None, now, reachable=False, missing=False)

        body = response.content[:MAX_ROBOTS_BYTES]
        parser = RobotFileParser()
        try:
            parser.parse(body.decode("utf-8", errors="replace").splitlines())
        except Exception as exc:  # pragma: no cover - parser is lenient
            logger.warning("robots_parse_failed", error_type=type(exc).__name__)
            return _CachedRobots(None, now, reachable=False, missing=False)

        return _CachedRobots(parser, now, reachable=True, missing=False)

    def clear(self) -> None:
        self._entries.clear()
