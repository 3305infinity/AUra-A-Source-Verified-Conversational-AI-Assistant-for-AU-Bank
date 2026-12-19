"""`Host` header validation.

Why the API validates this at all
---------------------------------
`deploy/nginx.conf.template` serves with `server_name _;` — it answers for any
name that resolves to it — and forwards the client's value through with
`proxy_set_header Host $host`. So nothing in front of the application decides
which hostnames it answers for. Whatever a client sends arrives intact, and
until now the API accepted all of it.

An unvalidated `Host` is the input to web-cache poisoning and to any absolute
URL built from the request. AUra does not build such URLs today, which is why
this is a hardening control rather than a live bug — but "no code currently
reads it" is a property of today's code, not a boundary, and the cheapest
moment to make it a boundary is before something starts reading it.

What is rejected
----------------
Two separate failures, both answered with 400:

* **Unexpected** — a well-formed hostname that is not on the allowlist.
* **Malformed** — a value that is not a hostname at all: whitespace or control
  characters (request-splitting shapes), an embedded scheme or path, a bad
  port, an unbracketed IPv6 literal, more than one `Host` header.

Both are refused the same way, and the response says only that the header was
rejected. Reporting *which* allowlist it missed would turn the endpoint into a
way to enumerate the deployment's hostnames.

Why not `TrustedHostMiddleware`
-------------------------------
Starlette ships one, and it takes the port off with `host.split(":")[0]`. That
is wrong for a bracketed IPv6 literal: `[::1]:8000` becomes `[`, so a request
to `http://[::1]:8000/health` is refused no matter how the allowlist is
written. Vite binds `[::1]` on this platform, so that address is a normal part
of local work here, and a control that breaks a documented development flow
gets switched off. It also does not distinguish malformed from unexpected, and
replies in plain text — every other error from this API is the standard
envelope, and a client that parses errors should not need a special case.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable

import structlog
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.errors import ErrorCode, error_body, new_correlation_id

__all__ = ["HostValidationMiddleware", "normalise_allowed_host", "normalise_host"]

logger = structlog.get_logger(__name__)

#: RFC 1035 ceiling. Anything longer is not a name anyone can have registered.
_MAX_HOST_CHARS = 255

#: One label of a DNS name. Underscore is tolerated because container and
#: service DNS names use it and refusing them would break deployments without
#: closing anything: the characters that matter here are the ones a hostname
#: can never contain -- whitespace, `/`, `@`, `:`, control bytes.
_LABEL = r"[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?"
_HOSTNAME_RE = re.compile(rf"^{_LABEL}(?:\.{_LABEL})*$")


def _is_port(value: str) -> bool:
    """True for the port portion of an authority, including its colon."""
    if not value.startswith(":"):
        return False
    digits = value[1:]
    return digits.isdigit() and 0 < int(digits) <= 65535


def normalise_host(raw: str) -> str | None:
    """The hostname from a `Host` header value, or `None` if it is malformed.

    The port is discarded: a deployment is identified by its name, and a
    request arriving on the port the server is listening on tells us nothing
    the socket did not already. Case is normalised because DNS is
    case-insensitive and an allowlist that missed `EXAMPLE.COM` would be a
    bypass rather than a stricter rule.

    `None` means "not a hostname", which is reported separately from "not an
    allowed hostname" so that an operator reading the logs can tell a
    misconfigured proxy apart from a probe.
    """
    value = raw.strip()
    if not value or len(value) > _MAX_HOST_CHARS:
        return None
    # Whitespace or control bytes inside the value are never legitimate, and
    # are the shape header-smuggling takes. `strip()` above handles only the
    # ends, which is the benign case.
    if any(char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F for char in value):
        return None

    if value.startswith("["):
        # Bracketed IPv6: `[::1]` or `[::1]:8000`.
        closing = value.find("]")
        if closing == -1:
            return None
        literal, remainder = value[1:closing], value[closing + 1 :]
        if remainder and not _is_port(remainder):
            return None
        try:
            # Round-tripped through the parser so that the allowlist compares
            # one canonical spelling: `[0:0:0:0:0:0:0:1]` and `[::1]` are the
            # same address and must not be two different entries.
            return str(ipaddress.IPv6Address(literal))
        except ValueError:
            return None

    host, separator, port = value.partition(":")
    if separator and not _is_port(f":{port}"):
        # Covers both a bad port and a bare IPv6 literal, which must be
        # bracketed in a `Host` header precisely because of this ambiguity.
        return None

    host = host.lower()
    # A trailing dot names the same host via the DNS root. Normalising it away
    # keeps `example.com.` from being a second spelling that slips an
    # allowlist written without one.
    if host.endswith(".") and host != ".":
        host = host[:-1]
    if not host:
        return None

    if _HOSTNAME_RE.match(host):
        return host
    try:
        # An IPv4 literal: dotted-quad digits pass the hostname pattern above
        # in most spellings, but `ipaddress` rejects the invalid ones.
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        return None


def normalise_allowed_host(entry: str) -> str | None:
    """A configured allowlist entry, normalised to compare against a header.

    Separate from `normalise_host` because the two accept different things. A
    `Host` header carries an *authority*, where a bare IPv6 literal is
    ambiguous with a port and so must be bracketed. A config entry is just a
    name, and an operator writing `::1` has written something unambiguous.
    Requiring brackets there would reject the correct spelling of the address
    this deployment's own loopback uses.

    It is stricter in the other direction: a port is refused rather than
    stripped. `normalise_host` discards one because a real request legitimately
    carries it, but an operator who wrote `aura.example.com:8000` here believes
    the port is being matched. Silently answering for every port on that name
    would leave them holding a rule that does not do what it says.
    """
    value = entry.strip()
    if not value:
        return None
    bare = value[1:-1] if value.startswith("[") and value.endswith("]") else value
    try:
        return str(ipaddress.ip_address(bare))
    except ValueError:
        pass
    if ":" in value:
        return None
    return normalise_host(value)


class HostValidationMiddleware(BaseHTTPMiddleware):
    """Refuse a request whose `Host` is malformed or not on the allowlist.

    Registered outermost, so it runs before authentication, rate limiting and
    body handling: a request for a hostname this deployment does not serve
    should cost nothing beyond parsing one header.
    """

    def __init__(self, app, allowed_hosts: Iterable[str]) -> None:  # type: ignore[no-untyped-def]
        super().__init__(app)
        # Normalised on the way in, so a config entry and a request header are
        # compared in the same spelling rather than as raw strings.
        self._allowed = frozenset(
            normalised
            for normalised in (normalise_allowed_host(host) for host in allowed_hosts)
            if normalised is not None
        )

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        raw_values = request.headers.getlist("host")
        if len(raw_values) > 1:
            # Two Host headers have no single correct interpretation, and
            # disagreeing interpretations between a cache, a proxy and the
            # application is the whole substance of request smuggling.
            return self._reject(request, "duplicate")

        raw = raw_values[0] if raw_values else ""
        if not raw:
            # HTTP/1.1 requires it; HTTP/2 synthesises it from `:authority`.
            # An absent value cannot be checked against an allowlist, so it
            # fails closed like any other unverifiable input.
            return self._reject(request, "missing")

        host = normalise_host(raw)
        if host is None:
            return self._reject(request, "malformed")
        if host not in self._allowed:
            return self._reject(request, "not_allowed")

        return await call_next(request)

    def _reject(self, request: Request, reason: str) -> JSONResponse:
        correlation_id = getattr(request.state, "correlation_id", None) or new_correlation_id()
        # The rejected value is deliberately not logged: it is attacker-chosen
        # and unbounded, and this is the one field on the request guaranteed
        # to reach the log line of a component that has not validated it yet.
        logger.warning(
            "host_header_rejected",
            reason=reason,
            # `request.scope`, not `request.url`: building the URL parses the
            # host we have just decided not to trust, and urllib raises on an
            # unclosed bracket -- turning a 400 into a 500 for exactly the
            # input this check exists to refuse.
            path=request.scope.get("path", ""),
            correlation_id=correlation_id,
        )
        return JSONResponse(
            status_code=400,
            content=error_body(
                ErrorCode.INVALID_HOST,
                "The Host header is not accepted by this server.",
                correlation_id,
            ),
        )
