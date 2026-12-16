"""JWKS retrieval and caching.

Separated from `auth.py` so that key management can be tested on its own,
without constructing tokens.

Design points that matter for correctness and safety:

* **Bounded cache.** Keys are held in a dict keyed by `kid`, capped at
  `_MAX_KEYS`. A JWKS document that tries to deliver thousands of keys cannot
  grow the process's memory without limit.
* **Key rotation.** An unknown `kid` triggers one forced refresh, rate-limited
  by `clerk_jwks_min_refresh_interval`. That handles legitimate rotation
  without turning a stream of forged `kid` values into a DoS amplifier against
  Clerk's JWKS endpoint.
* **Single-flight.** Concurrent refreshes are serialised by an asyncio lock, so
  a burst of requests arriving after expiry produces one fetch, not N.
* **Stale-on-error.** If a refresh fails but cached keys exist, the cached keys
  keep being used and the failure is logged. A transient JWKS outage degrades
  to "existing keys still work" rather than "all authentication fails".
* **No token material here.** This module never sees a JWT, only a `kid`.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from jwt.algorithms import RSAAlgorithm

from app.core.errors import AuthenticationError
from app.core.logging import get_logger

logger = get_logger(__name__)

# A JWKS with more keys than this is treated as hostile or misconfigured.
# Clerk publishes a small number; 50 is generous.
_MAX_KEYS = 50

# Only asymmetric signatures are acceptable. Permitting an HMAC algorithm here
# would open the classic confusion attack where a public key is used as an HMAC
# secret. `auth.py` pins the algorithm list again at decode time.
_ALLOWED_KEY_TYPES = frozenset({"RSA"})
_ALLOWED_ALGORITHMS = frozenset({"RS256", "RS384", "RS512"})


class JWKSCache:
    """Caches Clerk's JSON Web Key Set with bounded size and safe refresh."""

    def __init__(
        self,
        jwks_url: str,
        *,
        ttl_seconds: int = 600,
        min_refresh_interval: int = 30,
        timeout: float = 5.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._jwks_url = jwks_url
        self._ttl = ttl_seconds
        self._min_refresh_interval = min_refresh_interval
        self._timeout = timeout
        self._http_client = http_client

        self._keys: dict[str, Any] = {}
        self._fetched_at: float = 0.0
        self._last_refresh_attempt: float = 0.0
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    async def get_key(self, kid: str) -> Any:
        """Return the public key for `kid`, refreshing if necessary.

        Raises AuthenticationError when the key cannot be found. The message is
        deliberately generic — a caller probing for valid `kid` values learns
        nothing from it.
        """
        if not kid:
            raise AuthenticationError("Token is missing a key identifier.")

        if self._is_expired():
            await self._refresh(force=False)

        key = self._keys.get(kid)
        if key is not None:
            return key

        # Unknown kid: possibly a legitimate rotation we have not picked up.
        # One rate-limited forced refresh, then give up.
        if self._may_force_refresh():
            logger.info("jwks_unknown_kid_refresh", kid_present=bool(kid))
            await self._refresh(force=True)
            key = self._keys.get(kid)
            if key is not None:
                return key

        raise AuthenticationError("Token signing key is not recognised.")

    async def warm(self) -> bool:
        """Pre-load keys at startup. Returns success; never raises.

        Called from the lifespan handler so that the first authenticated request
        does not pay the fetch, and so a misconfigured JWKS URL shows up in the
        startup log rather than as a confusing 401 later.
        """
        try:
            await self._refresh(force=True)
        except Exception as exc:
            logger.warning("jwks_warm_failed", error_type=type(exc).__name__)
            return False
        return bool(self._keys)

    @property
    def key_count(self) -> int:
        return len(self._keys)

    @property
    def is_populated(self) -> bool:
        return bool(self._keys)

    def clear(self) -> None:
        self._keys.clear()
        self._fetched_at = 0.0
        self._last_refresh_attempt = 0.0

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _is_expired(self) -> bool:
        if not self._keys:
            return True
        return (time.monotonic() - self._fetched_at) > self._ttl

    def _may_force_refresh(self) -> bool:
        return (time.monotonic() - self._last_refresh_attempt) >= self._min_refresh_interval

    async def _refresh(self, *, force: bool) -> None:
        async with self._lock:
            # Another coroutine may have refreshed while we waited for the lock.
            if not force and not self._is_expired():
                return
            if force and not self._may_force_refresh() and self._keys:
                return

            self._last_refresh_attempt = time.monotonic()
            try:
                document = await self._fetch()
            except Exception as exc:
                # Stale-on-error: keep serving with what we have.
                if self._keys:
                    logger.warning(
                        "jwks_refresh_failed_using_cache",
                        error_type=type(exc).__name__,
                        cached_keys=len(self._keys),
                    )
                    return
                logger.error("jwks_refresh_failed", error_type=type(exc).__name__)
                raise AuthenticationError(
                    "Unable to verify token signing keys at this time."
                ) from exc

            parsed = self._parse(document)
            if parsed:
                self._keys = parsed
                self._fetched_at = time.monotonic()
                logger.info("jwks_refreshed", key_count=len(parsed))
            elif not self._keys:
                raise AuthenticationError("No usable token signing keys are available.")

    async def _fetch(self) -> dict[str, Any]:
        if self._http_client is not None:
            response = await self._http_client.get(self._jwks_url, timeout=self._timeout)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(self._jwks_url)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("JWKS document is not a JSON object")
        return payload

    def _parse(self, document: dict[str, Any]) -> dict[str, Any]:
        """Convert a JWKS document into {kid: public_key}.

        Keys with an unexpected type or algorithm are skipped rather than
        rejected wholesale, so one malformed entry cannot deny service for the
        rest. Each skip is counted and logged.
        """
        raw_keys = document.get("keys")
        if not isinstance(raw_keys, list):
            logger.warning("jwks_malformed_no_keys_array")
            return {}

        parsed: dict[str, Any] = {}
        skipped = 0

        for entry in raw_keys[:_MAX_KEYS]:
            if not isinstance(entry, dict):
                skipped += 1
                continue

            kid = entry.get("kid")
            kty = entry.get("kty")
            alg = entry.get("alg", "RS256")

            if not isinstance(kid, str) or not kid:
                skipped += 1
                continue
            if kty not in _ALLOWED_KEY_TYPES or alg not in _ALLOWED_ALGORITHMS:
                skipped += 1
                continue

            try:
                parsed[kid] = RSAAlgorithm.from_jwk(entry)
            except Exception:
                skipped += 1
                continue

        if skipped:
            logger.warning("jwks_entries_skipped", skipped=skipped, accepted=len(parsed))
        if len(raw_keys) > _MAX_KEYS:
            logger.warning("jwks_truncated", received=len(raw_keys), cap=_MAX_KEYS)

        return parsed
