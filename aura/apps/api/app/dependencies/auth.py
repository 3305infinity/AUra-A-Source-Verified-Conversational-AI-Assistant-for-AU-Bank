"""Authentication dependencies.

`get_current_user` is the single place where a verified identity becomes a
tenant. Routes depend on it; nothing else resolves identity. That is what makes
the Phase 0 SEC-01 fix enforceable rather than aspirational — a route cannot
forget to authenticate, because the `User` it needs only arrives through this
dependency.

The test override
-----------------
Step 3 requires a test-only override that "cannot be enabled in production". It
is guarded four ways, and all four must hold:

1. `settings.auth_test_override_enabled` is true.
2. `settings.env` is not `production`.
3. `settings.auth_test_override_secret` is non-empty and matches the
   `X-Aura-Test-Secret` header, compared with `secrets.compare_digest`.
4. The caller supplies an explicit issuer and subject.

`Settings._validate_production_safety` additionally refuses to construct
settings at all when the override is enabled with `AURA_ENV=production`, so the
process will not even start in that combination. Guard (2) is defence in depth
for the case where settings are built programmatically in a test.
"""

from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedIdentity, ClerkTokenVerifier
from app.core.config import Settings
from app.core.errors import (
    AuthenticationError,
    AuthNotConfiguredError,
    ErrorCode,
    ForbiddenError,
)
from app.core.logging import get_logger
from app.db.models import User
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.repositories.users import UserRepository

logger = get_logger(__name__)

TEST_IDENTITY_HEADER = "x-aura-test-identity"
TEST_ISSUER_HEADER = "x-aura-test-issuer"
TEST_SECRET_HEADER = "x-aura-test-secret"  # noqa: S105 - header name, not a secret


def get_verifier(request: Request) -> ClerkTokenVerifier:
    """Return the process-wide verifier built during lifespan startup.

    Sharing one instance is what makes the JWKS cache effective; a per-request
    verifier would refetch the key set on every call.
    """
    verifier = getattr(request.app.state, "token_verifier", None)
    if verifier is None:
        raise AuthNotConfiguredError()
    return verifier


def _extract_bearer_token(authorization: str | None) -> str:
    """Pull the token out of an Authorization header.

    The token itself is never logged, here or anywhere downstream (SEC-10).
    """
    if not authorization:
        raise AuthenticationError("Authentication token is required.", code=ErrorCode.AUTH_REQUIRED)

    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise AuthenticationError(
            "Authorization header must use the Bearer scheme.",
            code=ErrorCode.AUTH_REQUIRED,
        )

    token = parts[1].strip()
    if not token:
        raise AuthenticationError("Authentication token is required.", code=ErrorCode.AUTH_REQUIRED)
    return token


def _resolve_test_identity(
    settings: Settings,
    subject: str | None,
    issuer: str | None,
    supplied_secret: str | None,
) -> AuthenticatedIdentity | None:
    """Resolve a test-override identity, or None if the override does not apply."""
    if not settings.auth_test_override_enabled:
        return None

    # Defence in depth; Settings validation should already have refused this.
    if settings.is_production:
        logger.error("auth_test_override_blocked_in_production")
        return None

    if not settings.auth_test_override_secret:
        return None

    if not supplied_secret or not secrets.compare_digest(
        supplied_secret, settings.auth_test_override_secret
    ):
        logger.warning("auth_test_override_bad_secret")
        raise AuthenticationError("Invalid test override credentials.")

    if not subject or not subject.strip():
        raise AuthenticationError("Test override requires an explicit subject header.")
    if not issuer or not issuer.strip():
        raise AuthenticationError("Test override requires an explicit issuer header.")

    # Subject preserved verbatim — the override must not become a back door
    # that reintroduces the SEC-02 normalisation defect.
    return AuthenticatedIdentity(issuer=issuer, subject=subject)


async def get_identity(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_aura_test_identity: Annotated[str | None, Header()] = None,
    x_aura_test_issuer: Annotated[str | None, Header()] = None,
    x_aura_test_secret: Annotated[str | None, Header()] = None,
) -> AuthenticatedIdentity:
    """Resolve a verified identity, or raise.

    Identity NEVER comes from a request body, form field or query parameter.
    That is the whole point of Phase 0 SEC-01.
    """
    settings = get_app_settings(request)

    test_identity = _resolve_test_identity(
        settings, x_aura_test_identity, x_aura_test_issuer, x_aura_test_secret
    )
    if test_identity is not None:
        logger.debug("auth_test_override_used", identity=test_identity.log_id)
        return test_identity

    if not settings.auth_configured:
        # Fail closed: 503, never anonymous access.
        raise AuthNotConfiguredError()

    token = _extract_bearer_token(authorization)
    verifier = get_verifier(request)
    return await verifier.verify(token)


#: Issuer of the synthetic users created for anonymous widget sessions.
#: Duplicated from `services/widget/tokens.py` as a plain constant rather than
#: imported, because importing it here would make `dependencies/auth.py` --
#: which every route depends on -- import the widget package. The two are
#: pinned together by `test_widget_security.py`.
_WIDGET_IDENTITY_ISSUER = "aura:widget-session"


def reject_widget_identity(identity: AuthenticatedIdentity) -> None:
    """Refuse an anonymous widget identity on a first-party route.

    What actually keeps widget sessions out of the first-party API today is
    simpler than this function: `get_identity` only ever verifies Clerk tokens,
    so a widget session token presented to `/api/v1/conversations` is not
    rejected *as a widget token* -- it fails as a malformed Clerk token, which
    is the correct outcome by a less interesting route.

    This check exists for the two cases that bypass that:

    1. **A future change.** The obvious way to let the widget reuse
       first-party routes is to teach `get_identity` about widget tokens. That
       change would silently open every route in the application. With this
       check in place it opens none of them, and whoever wants one opened has
       to delete a named function to do it.
    2. **The test override.** `x-aura-test-issuer` sets an issuer verbatim, so
       without this check a test could mint a first-party identity in the
       widget's issuer namespace and collide with a real session's synthetic
       user.

    401 rather than 403: the token is not an acceptable credential *for this
    route*, and "forbidden" would confirm it was at least recognised.
    """
    if identity.issuer == _WIDGET_IDENTITY_ISSUER:
        logger.warning("widget_identity_rejected_on_first_party_route")
        raise AuthenticationError(
            "Authentication token is invalid.", code=ErrorCode.AUTH_INVALID_TOKEN
        )


async def get_current_user(
    identity: Annotated[AuthenticatedIdentity, Depends(get_identity)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> User:
    """Map a verified identity to its internal `User` row, creating on first use.

    The `(issuer, subject)` pair is used exactly as verified. `get_or_create`
    handles the concurrent-first-request race by catching the unique-violation
    and re-reading.
    """
    reject_widget_identity(identity)
    repo = UserRepository(session)
    user = await repo.get_or_create(identity.issuer, identity.subject)
    await session.commit()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
CurrentIdentity = Annotated[AuthenticatedIdentity, Depends(get_identity)]


async def require_admin(
    request: Request,
    identity: Annotated[AuthenticatedIdentity, Depends(get_identity)],
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Resolve an administrator, or refuse.

    Administrator status is decided from `settings.admin_subjects`, never from
    a column the API can write. The check is against the *verified identity*
    (issuer and subject straight from the JWT), not against the `User` row, so
    a tampered or duplicated user row cannot confer it either.

    Both parts are compared exactly and case-sensitively, for the same reason
    the users table is: `user_abc` and `USER_ABC` are different principals.
    """
    settings = get_app_settings(request)
    entry = f"{identity.issuer}|{identity.subject}"

    if entry not in settings.admin_subjects:
        # Deliberately not "you are not an admin" — that confirms the endpoint
        # exists and is worth attacking. Nothing about who *is* an admin leaks.
        logger.warning("admin_access_denied", identity=identity.log_id)
        raise ForbiddenError("Not permitted.")

    logger.info("admin_access_granted", identity=identity.log_id)
    return user


AdminUser = Annotated[User, Depends(require_admin)]
