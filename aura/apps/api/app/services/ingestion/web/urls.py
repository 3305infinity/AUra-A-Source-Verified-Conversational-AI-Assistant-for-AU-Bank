"""URL canonicalisation and validation.

Canonicalisation exists so that `https://Example.com/Page/?utm_source=x#top`
and `https://example.com/Page` are recognised as the same source. Without it the
registry accumulates duplicates, each with its own version history and its own
embeddings, and the duplicate-detection unique constraint never fires.

What is normalised, and what is deliberately not:

* Scheme and host are lowercased — DNS is case-insensitive.
* **The path is not lowercased.** Many web servers serve case-sensitive paths,
  so `/Rates` and `/rates` can be genuinely different documents.
* Default ports are removed; `https://x:443/` is `https://x/`.
* Fragments are removed — the server never sees them.
* Known tracking parameters are removed; all other query parameters are kept
  and sorted. Dropping unknown parameters would silently merge
  `?product=savings` with `?product=current`.
* A trailing slash is removed except on the site root.

Only `http` and `https` are accepted. `file://`, `ftp://`, `javascript:` and
`data:` are rejected at the boundary rather than at each point of use.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ALLOWED_SCHEMES = frozenset({"http", "https"})

#: Analytics and campaign parameters that never change the content served.
TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "utm_id",
        "gclid",
        "fbclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "ref",
        "referrer",
        "_ga",
        "igshid",
    }
)

DEFAULT_PORTS = {"http": 80, "https": 443}

#: Path fragments that indicate authenticated or customer-specific pages.
#: Step 4 forbids crawling these outright, so the check is on the URL rather
#: than left to whatever the server happens to return.
FORBIDDEN_PATH_MARKERS = (
    "/login",
    "/signin",
    "/sign-in",
    "/logout",
    "/netbanking",
    "/net-banking",
    "/internetbanking",
    "/account/",
    "/accounts/",
    "/myaccount",
    "/my-account",
    "/profile",
    "/dashboard",
    "/customer/",
    "/admin",
    "/register",
    "/signup",
    "/sign-up",
    "/otp",
    "/reset-password",
    "/forgot-password",
    "/transaction",
    "/statement",
    "/kyc",
)


class InvalidURLError(ValueError):
    """The URL cannot be accepted as a source."""


@dataclass(frozen=True, slots=True)
class CanonicalURL:
    url: str
    scheme: str
    host: str
    path: str

    @property
    def domain(self) -> str:
        """Registrable host, lowercased, without port."""
        return self.host


def canonicalize_url(raw: str) -> CanonicalURL:
    """Normalise a URL, or raise `InvalidURLError`."""
    if not raw or not raw.strip():
        raise InvalidURLError("URL must not be empty.")

    candidate = raw.strip()
    # Reject control characters outright: they are used to smuggle a second
    # request line past a naive parser.
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in candidate):
        raise InvalidURLError("URL contains control characters.")

    parts = urlsplit(candidate)

    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise InvalidURLError(
            f"Only http and https URLs may be registered; got '{scheme or 'none'}'."
        )

    if not parts.hostname:
        raise InvalidURLError("URL has no host.")

    host = parts.hostname.lower()
    if "@" in parts.netloc:
        # Credentials in a URL are both a secret-handling problem and a classic
        # way to disguise the real host: https://trusted.com@evil.example.
        raise InvalidURLError("URL must not contain embedded credentials.")

    port = parts.port
    netloc = host
    if port is not None and port != DEFAULT_PORTS.get(scheme):
        netloc = f"{host}:{port}"

    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/") or "/"

    kept = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS
    ]
    query = urlencode(sorted(kept), doseq=True)

    # Fragment dropped: it is never sent to the server, so two URLs differing
    # only by fragment fetch identical content.
    normalized = urlunsplit((scheme, netloc, path, query, ""))
    return CanonicalURL(url=normalized, scheme=scheme, host=host, path=path)


def is_customer_specific(url: str) -> bool:
    """Whether a URL looks like a login or customer page.

    Pattern matching, so it is necessarily incomplete — it is a guard against
    an obvious mistake, not a security boundary. The allowlist is the boundary.
    """
    lowered = urlsplit(url).path.lower()
    if not lowered.endswith("/"):
        lowered += "/"
    return any(marker in lowered for marker in FORBIDDEN_PATH_MARKERS)


def is_private_host(host: str) -> bool:
    """Whether a host resolves to a private, loopback or link-local address.

    SSRF defence. Every resolved address is checked, not just the first: a
    hostname can return both a public and a private record, and checking only
    one leaves the obvious bypass open.

    A host that cannot be resolved is treated as private — refusing to fetch
    something we cannot evaluate is the safe direction.
    """
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is not None:
        return is_blocked_address(literal)

    try:
        resolved = socket.getaddrinfo(host, None)
    except OSError:
        return True

    addresses = {info[4][0] for info in resolved}
    if not addresses:
        return True

    for address in addresses:
        try:
            if is_blocked_address(ipaddress.ip_address(address)):
                return True
        except ValueError:
            return True
    return False


def is_blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Reject anything that is not a plain, routable public address.

    `is_global` is deliberately the primary test rather than a list of
    exclusions: it fails closed for reserved ranges nobody thought to list,
    including the cloud metadata endpoint at 169.254.169.254.
    """
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or not address.is_global
    )


def registrable_domain(host: str) -> str:
    """Host, lowercased and stripped of a leading `www.`.

    Not a public-suffix implementation. Allowlist entries are compared on the
    full host with an explicit `include_subdomains` flag, so a correct PSL is
    not required to make the allowlist safe.
    """
    lowered = host.lower().strip(".")
    return lowered[4:] if lowered.startswith("www.") else lowered
