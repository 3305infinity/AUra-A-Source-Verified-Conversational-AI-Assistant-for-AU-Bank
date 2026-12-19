"""Dependencies for the public widget boundary.

The shape of this module is the security argument. A widget session reaches a
route only when that route asks for `WidgetContext`, and a route that asks for
`CurrentUser` — which is every pre-existing route in the application — refuses
a widget token outright (see `dependencies/auth.py::reject_widget_identity`).

So the set of things a widget can do is exactly the set of routes written for
it, and it stays that way without anyone having to remember. Adding an admin
endpoint next month cannot expose it to anonymous embedders, because the new
endpoint will use `CurrentUser` like all the others.

Resolution order is cheapest-and-most-discriminating first, the same ordering
`core/auth.py` uses:

1. Is the widget boundary configured at all? If not, 404 — not 503. An
   unconfigured deployment should look like it has no such feature rather than
   advertise a disabled one to someone probing for it.
2. Rate-limit the caller *before* touching the database, so a flood costs no
   queries.
3. Resolve the widget id from the path. Unknown, revoked and inactive all
   produce the same 404.
4. Check Origin against the widget's allowlist.
5. Only then verify the token and mint or load the session's synthetic user.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Path, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import (
    AuthenticationError,
    ErrorCode,
    ForbiddenError,
    NotFoundError,
    RateLimitedError,
)
from app.core.logging import get_logger
from app.db.models import User, Widget
from app.dependencies.auth import _extract_bearer_token
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.repositories.users import UserRepository
from app.repositories.widgets import WidgetRepository
from app.services.widget.origins import origin_allowed
from app.services.widget.tokens import (
    WIDGET_IDENTITY_ISSUER,
    WidgetSession,
    verify_session_token,
)

logger = get_logger(__name__)

WidgetIdPath = Annotated[str, Path(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")]


@dataclass(frozen=True, slots=True)
class WidgetContext:
    """Everything a widget route needs, already proven.

    `user` is the session's own synthetic tenant, never the widget owner's.
    `widget.owner_id` is present but is only ever used to attribute the embed,
    not to grant access to that tenant's data.
    """

    widget: Widget
    session: WidgetSession
    user: User

    def require(self, scope: str) -> None:
        if not self.session.has(scope):
            # The token was valid but does not carry this capability, so this
            # is 403 and not 401: renewing will not help. It used to raise
            # `AuthenticationError` -- a 401 -- directly against the comment
            # that said otherwise, and the widget client retries a 401 once by
            # re-opening its session, so an insufficient scope cost a pointless
            # handshake and then failed anyway.
            raise ForbiddenError("This widget session does not permit that action.")


async def _limit(request: Request, key: str, limit: int) -> None:
    """Apply a rate-limit check, or do nothing when no limiter is installed."""
    limiter = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        return
    decision = await limiter.check(key, limit=limit)
    if not decision.allowed:
        raise RateLimitedError(retry_after=decision.retry_after, limit=decision.limit)


def client_key(request: Request) -> str:
    """A best-effort client identifier for rate limiting.

    `request.client.host` behind a proxy is the proxy. That is a real
    limitation and it is not solved here by trusting `X-Forwarded-For`, which
    any client can set: trusting it would let one attacker present as a
    different client on every request and defeat the limiter entirely. A
    deployment behind a trusted proxy should enforce rate limits at that proxy,
    or terminate with a configuration that rewrites the peer address.

    Documented in `docs/widget-security.md` as an accepted limitation.
    """
    client = request.client
    return client.host if client else "unknown"


async def load_widget(
    widget_id: WidgetIdPath,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Widget:
    """Resolve a live widget from its public id, or 404.

    Unknown, revoked and "feature not configured" are the same response. §5.9
    asks that widget-id enumeration not expose tenant information, and the
    cheapest way to guarantee that is to make the three cases
    indistinguishable from outside while logging which one happened.
    """
    if not settings.widget_enabled:
        raise NotFoundError("No such widget.")

    await _limit(
        request, f"widget-lookup:{client_key(request)}", settings.rate_limit_session_per_minute
    )

    repo = WidgetRepository(session)
    widget = await repo.get_by_public_id(widget_id)

    if widget is None:
        logger.info("widget_lookup_miss")
        raise NotFoundError("No such widget.")
    if not widget.is_live:
        # Logged distinctly so an operator can tell a revoked embed still in
        # the wild from a probe. The client cannot.
        logger.info("widget_lookup_revoked", widget_id=widget.public_id)
        raise NotFoundError("No such widget.")

    # Per-widget ceiling across every visitor, so one embed cannot be used to
    # amplify load by opening unlimited sessions from many addresses.
    await _limit(request, f"widget:{widget.public_id}", settings.rate_limit_widget_per_minute)
    return widget


async def require_allowed_origin(
    request: Request,
    widget: Annotated[Widget, Depends(load_widget)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    origin: Annotated[str | None, Header()] = None,
) -> Widget:
    """Refuse a browser request from an origin the tenant never registered.

    Not authentication. See `services/widget/origins.py` for why, and
    `docs/widget-security.md` for what is actually doing the work.
    """
    if not settings.widget_require_origin:
        return widget

    if not origin_allowed(origin, widget.allowed_origins):
        # The response says nothing about which origins *are* allowed. Echoing
        # the allowlist would turn one widget id into a map of the customer's
        # domains, including any staging host they registered.
        logger.warning("widget_origin_rejected", widget_id=widget.public_id)
        raise NotFoundError("No such widget.")
    return widget


async def get_widget_context(
    request: Request,
    widget: Annotated[Widget, Depends(require_allowed_origin)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> WidgetContext:
    """Verify the session token and resolve its own synthetic tenant."""
    token = _extract_bearer_token(authorization)
    session = verify_session_token(settings, token)

    # The token names a widget. If that is not the widget in the path, the
    # request is refused -- otherwise a session opened on a permissive widget
    # could be replayed against a stricter one belonging to another tenant.
    if session.widget_id != widget.public_id:
        logger.warning("widget_session_widget_mismatch", widget_id=widget.public_id)
        raise AuthenticationError("Widget session is invalid.", code=ErrorCode.AUTH_INVALID_TOKEN)

    await _limit(
        request,
        f"widget-msg:{session.widget_id}:{session.session_id}",
        settings.rate_limit_messages_per_minute,
    )

    # One `User` row per session. This is the whole tenant-isolation story:
    # the widget visitor is a tenant of one, so every existing `owner_id`
    # predicate in the application already separates them from the widget's
    # owner and from every other visitor, with no new mechanism to audit.
    users = UserRepository(db)
    user = await users.get_or_create(WIDGET_IDENTITY_ISSUER, session.auth_subject)
    await db.commit()

    # Scopes are checked by the routes, not here. Requiring `ask` in the
    # shared dependency made the split cosmetic: a token issued with only
    # `feedback` could not reach the feedback route either, so there was no
    # such thing as a narrower token. Each route states what it needs.
    return WidgetContext(widget=widget, session=session, user=user)


WidgetCtx = Annotated[WidgetContext, Depends(get_widget_context)]
PublicWidget = Annotated[Widget, Depends(require_allowed_origin)]
