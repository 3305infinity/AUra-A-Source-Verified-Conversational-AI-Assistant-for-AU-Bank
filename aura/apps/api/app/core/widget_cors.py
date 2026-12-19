"""Per-widget CORS for the public embed boundary.

Why the global CORS middleware cannot do this
---------------------------------------------
`CORSMiddleware` is configured with one static origin list at startup. The
widget's allowed origins live in the database, differ per widget, and change
whenever a customer edits their registration. A static list would mean
redeploying the API to onboard a customer.

What this middleware does, and the order it does it in
------------------------------------------------------
It handles **only** paths under `/api/v1/widget/`. Everything else passes
straight through to the existing global middleware, unchanged — the first-party
app's CORS behaviour is not touched by this file.

For a widget path it reads the widget id out of the URL, looks up the
registration, and echoes the request's `Origin` only if it exactly matches that
widget's allowlist.

Three decisions worth stating plainly
-------------------------------------
**No credentials.** `Access-Control-Allow-Credentials` is never sent. The
widget authenticates with a bearer token in a header, not a cookie, so there is
nothing for the browser to attach — and `allow_credentials` combined with a
dynamically echoed origin is the classic way to turn a reflective CORS policy
into account takeover. Not sending it makes that mistake unavailable.

**Echo, never wildcard.** `*` would let any site on the internet embed a
customer's widget id. The whole point of the allowlist is that it does not.

**`Vary: Origin` on every widget response.** Without it a CDN or shared cache
can serve the allow-header computed for one origin to a request from another.
It is sent on refusals too, for the same reason.

What it is not
--------------
Not authentication. §5.8. A browser sets `Origin` honestly; `curl` does not
have to send one at all. This middleware stops a customer's public widget id
from being embedded on a page they never approved. It stops nothing scripted.
The session token, its TTL, its scopes, its per-session tenant and the rate
limiter are what bound abuse.
"""

from __future__ import annotations

import re

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging import get_logger
from app.services.widget.origins import origin_allowed

logger = get_logger(__name__)

#: `/api/v1/widget/{public_id}/...`. The id charset matches the path validator
#: on the routes themselves, so a request this pattern does not match could not
#: have reached a widget route anyway.
_WIDGET_PATH = re.compile(r"^/api/v1/widget/(?P<widget_id>[A-Za-z0-9_\-]{16,64})(?:/|$)")

#: Only what the widget actually sends. `Authorization` for the session token,
#: `Content-Type` for JSON. No wildcard: a wildcard would permit headers that
#: no widget request needs and that a future bug might start trusting.
_ALLOWED_HEADERS = "Authorization, Content-Type"
_ALLOWED_METHODS = "GET, POST, PUT, OPTIONS"
_MAX_AGE = "600"


def _discard(response: Response, header: str) -> None:
    """Remove a header if present. `MutableHeaders` has no `pop`."""
    if header in response.headers:
        del response.headers[header]


class WidgetCORSMiddleware(BaseHTTPMiddleware):
    """Dynamic, per-widget CORS. Installed ahead of the global middleware."""

    # No sessionmaker is captured at construction. `get_sessionmaker()` is
    # resolved per request, which keeps this middleware bound to whatever the
    # process is actually using -- including the transaction-scoped
    # sessionmaker the test harness installs, so these paths are exercised
    # against the same rolled-back connection as the routes they guard.

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        match = _WIDGET_PATH.match(request.url.path)
        if match is None:
            return await call_next(request)

        origin = request.headers.get("origin")
        allowed = await self._is_allowed(match.group("widget_id"), origin)

        if request.method == "OPTIONS" and "access-control-request-method" in request.headers:
            # Answer the preflight here. It must not reach the route: the route
            # requires a session token, and a preflight never carries one.
            return self._preflight(origin, allowed)

        response = await call_next(request)
        self._decorate(response, origin, allowed)
        return response

    async def _is_allowed(self, widget_id: str, origin: str | None) -> bool:
        if origin is None:
            # A same-origin or non-browser request. Nothing to echo, and
            # nothing to refuse here -- the route's own origin check decides.
            return False

        # Imported lazily: this module is imported by `main.py` at startup,
        # before the model registry is necessarily warm, and the repository
        # pulls in the whole ORM.
        from app.db.session import get_sessionmaker
        from app.repositories.widgets import WidgetRepository

        try:
            async with get_sessionmaker()() as session:
                widget = await WidgetRepository(session).get_by_public_id(widget_id)
        except Exception as exc:  # pragma: no cover - defensive
            # A database failure must not turn into a 500 before the route has
            # had a chance to produce a real error. Refusing the CORS headers
            # is the safe direction: the browser blocks the read, and the
            # route's own handling still runs for non-browser callers.
            logger.warning("widget_cors_lookup_failed", error_type=type(exc).__name__)
            return False

        if widget is None or not widget.is_live:
            return False
        return origin_allowed(origin, list(widget.allowed_origins or []))

    @staticmethod
    def _preflight(origin: str | None, allowed: bool) -> Response:
        """Always 200, with or without the allow headers.

        A 403 preflight and a 200 preflight without `Allow-Origin` are both
        blocked by the browser, but the 200 leaks less: a status code that
        varies by whether the widget exists is an enumeration oracle that works
        without ever sending a token.
        """
        headers = {"Vary": "Origin"}
        if allowed and origin is not None:
            headers |= {
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": _ALLOWED_METHODS,
                "Access-Control-Allow-Headers": _ALLOWED_HEADERS,
                "Access-Control-Max-Age": _MAX_AGE,
            }
        return Response(status_code=200, headers=headers)

    @staticmethod
    def _decorate(response: Response, origin: str | None, allowed: bool) -> None:
        # The global CORSMiddleware runs inside this one and stamps its own
        # headers on the way out, including `Allow-Credentials: true`, which it
        # is configured with for the first-party app. On a widget path that
        # header must not survive: combined with an echoed origin it is the
        # reflective-CORS hole this boundary exists to avoid.
        #
        # Deleting it here rather than reconfiguring the global middleware
        # keeps the first-party app's behaviour exactly as it was.
        # `test_credentials_are_never_allowed` is what noticed it was being
        # added at all.
        # `MutableHeaders` supports `del`, not `pop`.
        _discard(response, "access-control-allow-credentials")

        # Always, including on refusals and errors: see the module docstring.
        existing = response.headers.get("vary")
        response.headers["Vary"] = f"{existing}, Origin" if existing else "Origin"

        if allowed and origin is not None:
            response.headers["Access-Control-Allow-Origin"] = origin
            # `Retry-After` has to be readable by the widget or it cannot show
            # a wait; by default a cross-origin response exposes almost no
            # headers to script.
            response.headers["Access-Control-Expose-Headers"] = "Retry-After"
        else:
            # An origin the inner middleware happened to allow is not an origin
            # this widget allows. Remove it rather than leave a stale value.
            _discard(response, "access-control-allow-origin")
