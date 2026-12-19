"""Widget session tokens: AUra-issued, symmetric, short-lived, narrow.

Why these are not Clerk tokens
------------------------------
A widget runs on a stranger's website with no signed-in user. There is nobody
for Clerk to authenticate. What the widget needs is not an identity but a
*capability*: permission to ask banking questions against one registered
widget, for a short while, and to do nothing else.

So this is a second token type, verified by a second code path, and the two
never meet:

* Clerk tokens are RS256, verified against a remote JWKS, and carry a human.
* Widget tokens are HS256, signed by this server with a local secret, and
  carry a throwaway session.

`app/dependencies/auth.py::get_current_user` **rejects** widget identities by
default. A route has to opt in through `dependencies/widget.py` to accept one.
Default-deny is what keeps the blast radius at the routes that were written for
it: adding a new admin endpoint tomorrow cannot accidentally expose it to the
widget, because it will use `CurrentUser` like every other route and a widget
identity will be refused there.

What the token does and does not prove
--------------------------------------
It proves the bearer completed a session handshake against a live widget id
from an allowed origin, within the TTL. It proves nothing about who they are,
and the widget id inside it is an identifier rather than a credential. All the
authority it carries is the authority of a brand-new empty tenant.

The owning tenant's `user_id` is deliberately **not** in the token and not
reachable from it. A widget session gets its own synthetic `User` row, so the
existing `owner_id` predicates — the same ones the first-party API has been
using since Phase 0 — isolate it from the tenant's real data for free. There is
no new isolation mechanism to get wrong.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import jwt

from app.core.config import Settings
from app.core.errors import AuthenticationError, ErrorCode
from app.core.logging import get_logger

logger = get_logger(__name__)

#: Issuer claim. Distinct from any Clerk issuer, and checked on verify, so a
#: widget token can never satisfy the Clerk path or vice versa.
WIDGET_ISSUER: Final = "aura:widget"

#: The auth issuer stored on the synthetic `User` row. Different from
#: `WIDGET_ISSUER` so that a database row is never mistaken for a token claim,
#: and distinctive enough to grep for when auditing which rows are anonymous.
WIDGET_IDENTITY_ISSUER: Final = "aura:widget-session"

ALGORITHM: Final = "HS256"

#: The only capabilities a widget session may hold. Anything not listed here
#: is unreachable; there is no "all" value and no wildcard.
SCOPE_ASK: Final = "widget:ask"
SCOPE_FEEDBACK: Final = "widget:feedback"
DEFAULT_SCOPES: Final[tuple[str, ...]] = (SCOPE_ASK, SCOPE_FEEDBACK)


@dataclass(frozen=True, slots=True)
class WidgetSession:
    """A verified widget session.

    Frozen for the same reason `AuthenticatedIdentity` is: once established,
    downstream code must not be able to widen it.
    """

    #: The widget's public id, as registered.
    widget_id: str
    #: Random per-session. Becomes the synthetic user's subject, so two
    #: sessions on the same widget are two tenants and cannot see each other.
    session_id: str
    scopes: frozenset[str]
    expires_at: int

    @property
    def auth_subject(self) -> str:
        """The verbatim subject for this session's synthetic `User` row.

        Includes the widget id so an operator can tell which embed a row came
        from, and the session id so two visitors never collide. Built here and
        nowhere else — if this string were assembled at a call site, a caller
        could omit the session id and merge every visitor onto one tenant.
        """
        return f"{self.widget_id}:{self.session_id}"

    def has(self, scope: str) -> bool:
        return scope in self.scopes


def issue_session_token(
    settings: Settings,
    widget_id: str,
    *,
    scopes: tuple[str, ...] = DEFAULT_SCOPES,
    session_id: str | None = None,
    now: datetime | None = None,
) -> tuple[str, WidgetSession]:
    """Mint a session token for `widget_id`.

    Raises:
        RuntimeError: the widget boundary is not configured. Callers check
            `settings.widget_enabled` first and 404; this is the backstop that
            makes an unconfigured deployment incapable of issuing a token even
            if a route forgets.
    """
    if not settings.widget_session_secret:
        raise RuntimeError("widget_session_secret is not configured")

    unknown = set(scopes) - set(DEFAULT_SCOPES)
    if unknown:
        # Not a user-facing error: reaching here means code asked for a
        # capability that does not exist, which is a bug rather than input.
        raise ValueError(f"unknown widget scopes: {sorted(unknown)}")

    moment = now or datetime.now(UTC)
    expires = moment + timedelta(seconds=settings.widget_session_ttl_seconds)
    sid = session_id or secrets.token_urlsafe(16)

    claims: dict[str, Any] = {
        "iss": WIDGET_ISSUER,
        "sub": sid,
        "wid": widget_id,
        "scp": list(scopes),
        "iat": int(moment.timestamp()),
        "exp": int(expires.timestamp()),
        # A random jti makes two tokens minted in the same second distinct,
        # which matters for the replay tests and for any future revocation
        # list. It is not itself a revocation mechanism.
        "jti": uuid.uuid4().hex,
    }

    token = jwt.encode(claims, settings.widget_session_secret, algorithm=ALGORITHM)
    session = WidgetSession(
        widget_id=widget_id,
        session_id=sid,
        scopes=frozenset(scopes),
        expires_at=int(expires.timestamp()),
    )
    # Widget id only. The session id is the secret-ish half and stays out.
    logger.info("widget_session_issued", widget_id=widget_id)
    return token, session


def verify_session_token(settings: Settings, token: str) -> WidgetSession:
    """Verify a widget session token.

    Raises:
        AuthenticationError: always, for every failure mode, with no detail
            that distinguishes "wrong signature" from "expired" beyond the
            error code the client needs in order to know whether renewing
            will help.
    """
    if not settings.widget_session_secret:
        raise AuthenticationError(
            "Widget sessions are not available.", code=ErrorCode.AUTH_NOT_CONFIGURED
        )
    if not token or not token.strip():
        raise AuthenticationError("Widget session is required.", code=ErrorCode.AUTH_REQUIRED)

    try:
        claims = jwt.decode(
            token,
            settings.widget_session_secret,
            # Pinned. Without an explicit list PyJWT would accept whatever the
            # header advertises, which is the algorithm-confusion hole.
            algorithms=[ALGORITHM],
            issuer=WIDGET_ISSUER,
            options={
                "require": ["exp", "iat", "sub", "iss"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_iat": True,
                "verify_iss": True,
            },
        )
    except jwt.ExpiredSignatureError as exc:
        # The widget renews on this code rather than showing an error, so it
        # has to be distinguishable from a token that was never valid.
        raise AuthenticationError(
            "Widget session has expired.", code=ErrorCode.AUTH_EXPIRED_TOKEN
        ) from exc
    except jwt.InvalidTokenError as exc:
        logger.info("widget_session_rejected", error_type=type(exc).__name__)
        raise AuthenticationError(
            "Widget session is invalid.", code=ErrorCode.AUTH_INVALID_TOKEN
        ) from exc

    widget_id = claims.get("wid")
    if not isinstance(widget_id, str) or not widget_id:
        raise AuthenticationError("Widget session is invalid.", code=ErrorCode.AUTH_INVALID_TOKEN)

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject:
        raise AuthenticationError("Widget session is invalid.", code=ErrorCode.AUTH_INVALID_TOKEN)

    raw_scopes = claims.get("scp")
    scopes = (
        frozenset(s for s in raw_scopes if isinstance(s, str) and s in DEFAULT_SCOPES)
        if isinstance(raw_scopes, list)
        else frozenset()
    )

    return WidgetSession(
        widget_id=widget_id,
        session_id=subject,
        scopes=scopes,
        expires_at=int(claims["exp"]),
    )
