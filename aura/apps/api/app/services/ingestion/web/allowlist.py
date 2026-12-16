"""Approved-source allowlist (Phase 2 Step 4).

The single most important property: **a missing or empty allowlist means
nothing is crawlable.** There is no implicit "allow the bank's own domain", no
wildcard, and no fallback. Step 4 says not to assume every AU Bank URL is
approved, and the only way to honour that is to require each one to be listed.

AUra ships with `config/approved_sources.example.yaml`, which contains **no
URLs**. Inventing plausible-looking AU Bank URLs would be worse than useless:
they would look authoritative, and a reviewer would have no way to tell which
entries were approved and which were guessed.

Matching is explicit:

* A domain entry matches that exact host. `include_subdomains: true` extends it
  to subdomains, and only then.
* `path_prefixes`, when present, restricts the entry to those paths. An entry
  without them allows any path on the domain.
* `denied_path_prefixes` always wins over an allow.

The allowlist is loaded once and cached by file mtime, so editing it takes
effect without a restart but is not re-read on every request.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from app.core.logging import get_logger
from app.services.ingestion.web.urls import (
    InvalidURLError,
    canonicalize_url,
    is_customer_specific,
)

logger = get_logger(__name__)


class AllowlistError(ValueError):
    """The allowlist file could not be parsed."""


@dataclass(frozen=True, slots=True)
class AllowlistEntry:
    domain: str
    include_subdomains: bool = False
    path_prefixes: tuple[str, ...] = ()
    denied_path_prefixes: tuple[str, ...] = ()
    note: str | None = None

    def matches_host(self, host: str) -> bool:
        host = host.lower().strip(".")
        if host == self.domain:
            return True
        # The leading dot matters: without it, "evilaubank.in" would match an
        # entry for "aubank.in".
        return self.include_subdomains and host.endswith(f".{self.domain}")

    def allows_path(self, path: str) -> bool:
        normalized = path or "/"
        if any(normalized.startswith(prefix) for prefix in self.denied_path_prefixes):
            return False
        if not self.path_prefixes:
            return True
        return any(normalized.startswith(prefix) for prefix in self.path_prefixes)


@dataclass(frozen=True, slots=True)
class AllowlistDecision:
    allowed: bool
    reason: str
    entry: AllowlistEntry | None = None


@dataclass(frozen=True, slots=True)
class Allowlist:
    entries: tuple[AllowlistEntry, ...] = field(default_factory=tuple)
    source_path: Path | None = None

    @property
    def is_empty(self) -> bool:
        return not self.entries

    def check(self, url: str) -> AllowlistDecision:
        """Decide whether `url` may be fetched. Fails closed on every doubt."""
        if self.is_empty:
            return AllowlistDecision(
                allowed=False,
                reason=(
                    "The approved-source allowlist is empty, so no URL may be "
                    "crawled. Add approved domains to "
                    f"{self.source_path or 'the allowlist file'}."
                ),
            )

        try:
            canonical = canonicalize_url(url)
        except InvalidURLError as exc:
            return AllowlistDecision(allowed=False, reason=str(exc))

        if is_customer_specific(canonical.url):
            return AllowlistDecision(
                allowed=False,
                reason=(
                    "This URL looks like a login or customer-specific page. "
                    "AUra never crawls authenticated or per-customer content."
                ),
            )

        host = canonical.host
        matching = [entry for entry in self.entries if entry.matches_host(host)]
        if not matching:
            return AllowlistDecision(
                allowed=False,
                reason=f"Domain '{host}' is not on the approved-source allowlist.",
            )

        for entry in matching:
            if entry.allows_path(canonical.path):
                return AllowlistDecision(allowed=True, reason="Approved.", entry=entry)

        return AllowlistDecision(
            allowed=False,
            reason=(
                f"Domain '{host}' is approved, but path '{canonical.path}' is "
                "outside the approved path prefixes."
            ),
        )

    def allows(self, url: str) -> bool:
        return self.check(url).allowed


def _parse(data: object, source_path: Path | None) -> Allowlist:
    """Build an allowlist from parsed YAML, rejecting anything malformed.

    Strict on purpose: a typo in this file must be a loud error, not a silently
    ignored entry that leaves an operator believing a source is approved when
    it is not — or, worse, a malformed entry that widens access.
    """
    if data is None:
        return Allowlist(source_path=source_path)
    if not isinstance(data, dict):
        raise AllowlistError("Allowlist must be a YAML mapping.")

    raw_sources = data.get("approved_sources") or []
    if not isinstance(raw_sources, list):
        raise AllowlistError("'approved_sources' must be a list.")

    entries: list[AllowlistEntry] = []
    for index, item in enumerate(raw_sources):
        if not isinstance(item, dict):
            raise AllowlistError(f"approved_sources[{index}] must be a mapping.")

        domain = item.get("domain")
        if not isinstance(domain, str) or not domain.strip():
            raise AllowlistError(f"approved_sources[{index}] needs a non-empty 'domain'.")
        if "/" in domain or ":" in domain:
            raise AllowlistError(
                f"approved_sources[{index}].domain must be a bare host "
                f"(no scheme, path or port); got '{domain}'."
            )

        include_subdomains = item.get("include_subdomains", False)
        if not isinstance(include_subdomains, bool):
            raise AllowlistError(
                f"approved_sources[{index}].include_subdomains must be true or false."
            )

        entries.append(
            AllowlistEntry(
                domain=domain.strip().lower().strip("."),
                include_subdomains=include_subdomains,
                path_prefixes=_string_tuple(item.get("path_prefixes"), index, "path_prefixes"),
                denied_path_prefixes=_string_tuple(
                    item.get("denied_path_prefixes"), index, "denied_path_prefixes"
                ),
                note=item.get("note") if isinstance(item.get("note"), str) else None,
            )
        )

    return Allowlist(entries=tuple(entries), source_path=source_path)


def _string_tuple(value: object, index: int, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise AllowlistError(f"approved_sources[{index}].{field_name} must be a list of strings.")
    return tuple(item if item.startswith("/") else f"/{item}" for item in value)


def load_allowlist(path: Path) -> Allowlist:
    """Read and parse the allowlist. A missing file yields an EMPTY allowlist."""
    if not path.is_file():
        logger.warning(
            "allowlist_missing",
            path=str(path),
            detail="No URL can be crawled until approved sources are configured.",
        )
        return Allowlist(source_path=path)

    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise AllowlistError(f"Could not parse the allowlist file: {type(exc).__name__}") from exc

    allowlist = _parse(data, path)
    logger.info("allowlist_loaded", path=str(path), entries=len(allowlist.entries))
    return allowlist


# --------------------------------------------------------------------------- #
# mtime-keyed cache
# --------------------------------------------------------------------------- #

_CACHE: dict[str, tuple[float, Allowlist]] = {}
_CACHE_LOCK = threading.Lock()


def get_allowlist(path: Path) -> Allowlist:
    """Cached load, invalidated when the file's mtime changes.

    Editing the allowlist therefore takes effect without a restart, while a
    crawl does not re-read and re-parse the file for every URL.
    """
    key = str(path)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = -1.0

    cached = _CACHE.get(key)
    if cached is not None and cached[0] == mtime:
        return cached[1]

    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        allowlist = load_allowlist(path)
        _CACHE[key] = (mtime, allowlist)
    return allowlist


def clear_allowlist_cache() -> None:
    """Drop the cache. For tests."""
    with _CACHE_LOCK:
        _CACHE.clear()


def domain_of(url: str) -> str | None:
    """Host of a URL, or None when it cannot be parsed."""
    try:
        return canonicalize_url(url).host
    except InvalidURLError:
        host = urlsplit(url).hostname
        return host.lower() if host else None
