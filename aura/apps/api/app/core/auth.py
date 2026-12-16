"""Clerk JWT verification and the verified-identity type.

This module is the direct answer to Phase 0 SEC-01 and SEC-02.

**SEC-01** — Cook_GPT took the tenant identity from a request field
(`request.form["user"]`, `body["user"]`) and trusted it. Here, identity comes
from one place only: the `sub` claim of a JWT whose signature has been verified
against Clerk's JWKS. There is no code path that reads an identity from a body,
a form, a query parameter or an unverified header.

**SEC-02** — Cook_GPT derived storage keys by lower-casing the identity and
replacing punctuation, so `user_abc`, `user.abc`, `user-abc` and `USER_ABC` all
collapsed onto one tenant. Here the subject is stored **byte-for-byte as
issued**. `AuthenticatedIdentity` has no normalising behaviour, and
`tests/security/test_identity_collisions.py` asserts those four values remain
four distinct database rows.

Verification order is deliberate — cheapest and most discriminating checks run
before any cryptography:

1. Parse the header. Reject non-RSA / unexpected `alg` before fetching a key.
2. Look up the key by `kid` (may refresh the JWKS).
3. Verify signature, `exp`, `nbf`, `iat`, `iss` and — when configured — `aud`.
4. Require a non-empty `sub`.

Tokens are never logged. Failures log an error *class*, never token content.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

import jwt

from app.core.config import Settings
from app.core.errors import AuthenticationError, AuthNotConfiguredError, ErrorCode
from app.core.logging import get_logger, hash_identity
from app.core.security import JWKSCache

logger = get_logger(__name__)

# Pinned at decode time as well as in the JWKS parser. Passing an explicit list
# to `jwt.decode` is what prevents algorithm-confusion: PyJWT will not accept a
# token whose header advertises HS256 while we hold an RSA public key.
ALLOWED_ALGORITHMS: Final[list[str]] = ["RS256", "RS384", "RS512"]


@dataclass(frozen=True, slots=True)
class AuthenticatedIdentity:
    """An identity proven by a verified token.

    `issuer` and `subject` together form the stable identity key. Both are
    stored exactly as they appeared in the verified token — **no case folding,
    no punctuation substitution, no trimming**. See SEC-02.

    Instances are frozen: once established, an identity cannot be mutated by
    downstream code.
    """

    issuer: str
    subject: str
    # Claims retained for audit/debug. Never includes the raw token.
    session_id: str | None = None
    expires_at: int | None = None

    @property
    def identity_key(self) -> tuple[str, str]:
        """The composite key used to look up or create the internal user row."""
        return (self.issuer, self.subject)

    @property
    def log_id(self) -> str:
        """Hashed identifier safe to put in logs (SEC-10)."""
        return hash_identity(f"{self.issuer}|{self.subject}")

    def __repr__(self) -> str:
        # Defensive: an accidental repr() in a log line must not print the subject.
        return f"AuthenticatedIdentity({self.log_id})"


class ClerkTokenVerifier:
    """Verifies Clerk-issued JWTs against a cached JWKS."""

    def __init__(self, settings: Settings, jwks_cache: JWKSCache | None = None) -> None:
        self._settings = settings
        self._jwks = jwks_cache or JWKSCache(
            settings.effective_jwks_url,
            ttl_seconds=settings.clerk_jwks_cache_ttl,
            min_refresh_interval=settings.clerk_jwks_min_refresh_interval,
            timeout=settings.clerk_jwks_timeout,
        )

    @property
    def jwks(self) -> JWKSCache:
        return self._jwks

    async def verify(self, token: str) -> AuthenticatedIdentity:
        """Verify `token` and return the proven identity.

        Raises:
            AuthNotConfiguredError: Clerk is not configured (503, fail closed).
            AuthenticationError: the token is absent, malformed, expired, or
                otherwise not trustworthy (401).
        """
        if not self._settings.auth_configured:
            # Fail closed. Never degrade to trusting the caller.
            raise AuthNotConfiguredError()

        if not token or not token.strip():
            raise AuthenticationError(
                "Authentication token is required.", code=ErrorCode.AUTH_REQUIRED
            )

        kid = self._read_kid(token)
        key = await self._jwks.get_key(kid)
        claims = self._decode(token, key)
        return self._build_identity(claims)

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _read_kid(self, token: str) -> str:
        """Read `kid` from the unverified header.

        Reading an unverified header is safe *only* because nothing is trusted
        from it: `kid` selects a candidate key, and `alg` is checked against an
        allowlist before any key is fetched. The signature check that follows is
        what establishes trust.
        """
        try:
            header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError as exc:
            logger.info("auth_malformed_token_header", error_type=type(exc).__name__)
            raise AuthenticationError("Malformed authentication token.") from exc

        alg = header.get("alg")
        if alg not in ALLOWED_ALGORITHMS:
            # Covers alg:"none" and HMAC confusion attempts.
            logger.warning("auth_rejected_algorithm", algorithm=str(alg))
            raise AuthenticationError("Unsupported token signing algorithm.")

        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AuthenticationError("Token is missing a key identifier.")
        return kid

    def _decode(self, token: str, key: Any) -> dict[str, Any]:
        """Verify signature and registered claims."""
        audience = self._settings.clerk_audience or None

        options = {
            "require": ["exp", "iat", "sub"],
            "verify_signature": True,
            "verify_exp": True,
            "verify_nbf": True,
            "verify_iat": True,
            "verify_iss": True,
            # Only verify `aud` when one is configured. Documented in
            # docs/security-model.md: Clerk session tokens often carry no `aud`,
            # so requiring one unconditionally would reject valid tokens.
            "verify_aud": audience is not None,
        }

        try:
            return jwt.decode(
                token,
                key=key,
                algorithms=ALLOWED_ALGORITHMS,
                issuer=self._settings.clerk_issuer,
                audience=audience,
                leeway=self._settings.clerk_leeway,
                options=options,
            )
        except jwt.ExpiredSignatureError as exc:
            logger.info("auth_token_expired")
            raise AuthenticationError(
                "Authentication token has expired.", code=ErrorCode.AUTH_EXPIRED_TOKEN
            ) from exc
        except jwt.InvalidIssuerError as exc:
            logger.warning("auth_untrusted_issuer")
            raise AuthenticationError(
                "Authentication token was not issued by a trusted issuer.",
                code=ErrorCode.AUTH_UNTRUSTED_ISSUER,
            ) from exc
        except jwt.InvalidAudienceError as exc:
            logger.warning("auth_invalid_audience")
            raise AuthenticationError(
                "Authentication token audience is not accepted.",
                code=ErrorCode.AUTH_INVALID_AUDIENCE,
            ) from exc
        except jwt.MissingRequiredClaimError as exc:
            logger.info("auth_missing_claim", claim=str(exc.claim))
            raise AuthenticationError("Authentication token is missing required claims.") from exc
        except jwt.InvalidSignatureError as exc:
            logger.warning("auth_invalid_signature")
            raise AuthenticationError("Authentication token signature is invalid.") from exc
        except jwt.InvalidTokenError as exc:
            # Catch-all for PyJWT's remaining invalid-token subclasses.
            logger.info("auth_invalid_token", error_type=type(exc).__name__)
            raise AuthenticationError("Authentication token is invalid.") from exc

    def _build_identity(self, claims: dict[str, Any]) -> AuthenticatedIdentity:
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject.strip():
            raise AuthenticationError("Authentication token has no subject.")

        issuer = claims.get("iss")
        if not isinstance(issuer, str) or not issuer:
            raise AuthenticationError("Authentication token has no issuer.")

        # NOTE: `subject` is used verbatim. Do not add .lower(), .strip() or any
        # character substitution here — that is precisely the Cook_GPT defect
        # (SEC-02) that collapsed four distinct users onto one tenant.
        identity = AuthenticatedIdentity(
            issuer=issuer,
            subject=subject,
            session_id=claims.get("sid") if isinstance(claims.get("sid"), str) else None,
            expires_at=claims.get("exp") if isinstance(claims.get("exp"), int) else None,
        )
        logger.debug("auth_verified", identity=identity.log_id)
        return identity
