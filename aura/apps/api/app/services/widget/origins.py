"""Origin normalisation and matching for registered widgets.

What an Origin check is worth
-----------------------------
Request X §5.8 is explicit, and it is worth restating because the distinction
decides the whole design: **validate Origin where appropriate, but do not treat
CORS or Origin validation as authentication.**

A browser sets `Origin` itself and page JavaScript cannot change it, so for a
real browser the header is trustworthy. `curl` can send any value at all. So:

* The origin check stops a customer's widget id, which is public, from being
  embedded on a site the customer never approved — a real and common problem.
* It stops nothing whatsoever from a script. A script does not need to lie
  about its origin, because it can simply not send one.

Therefore the origin check is a deployment guard-rail, and the things that
actually bound abuse are the session TTL, the scopes, the per-session tenant
and the rate limiter.

Matching rules
--------------
Exact scheme + host + port. No wildcards, no subdomain globbing, no suffix
matching. `https://evil-example.com` must never match an allowlist entry of
`https://example.com`, and the cheapest way to guarantee that is to refuse to
implement any rule where it could.

The one normalisation applied is the default port: a browser sends
`https://example.com`, never `https://example.com:443`, so an operator who
registers the explicit form should not be silently broken.
"""

from __future__ import annotations

from urllib.parse import urlsplit

__all__ = ["normalise_origin", "origin_allowed"]

_DEFAULT_PORTS = {"http": 80, "https": 443}

#: `Origin: null` is what a browser sends from a sandboxed iframe, a `file://`
#: page or some redirect chains. It names no site, so it can never match an
#: allowlist entry, and it must not be normalised into something that could.
_OPAQUE = "null"


def normalise_origin(value: str | None) -> str | None:
    """Reduce an Origin header or a configured entry to `scheme://host[:port]`.

    Returns None when the value is absent, opaque, or not a usable origin.
    None is not an error here — the caller decides whether a missing origin is
    allowed — but it can never compare equal to a registered entry.
    """
    if value is None:
        return None

    candidate = value.strip()
    if not candidate or candidate == _OPAQUE:
        return None

    parts = urlsplit(candidate)
    scheme = parts.scheme.lower()
    # Only web origins. A `data:` or `file:` value has no authority component
    # and must not be allowed to normalise to something empty that then
    # compares equal to another empty value.
    if scheme not in _DEFAULT_PORTS:
        return None

    host = (parts.hostname or "").lower()
    if not host:
        return None

    # An Origin header carries no path, query or fragment. A configured entry
    # with a trailing path is an operator mistake; the path is dropped rather
    # than rejected so that "https://example.com/" works as intended.
    port = parts.port
    if port is None or port == _DEFAULT_PORTS[scheme]:
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def origin_allowed(origin: str | None, allowed: list[str]) -> bool:
    """True when `origin` exactly matches a normalised entry of `allowed`.

    A widget with an empty allowlist matches nothing. That is the fail-closed
    reading: a registration that never named a domain has not approved one.
    """
    normalised = normalise_origin(origin)
    if normalised is None:
        return False
    return any(normalised == normalise_origin(entry) for entry in allowed)
