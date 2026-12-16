"""Authentication security regression tests.

Every test here corresponds to a Phase 0 finding or a Step 8 requirement.
Signatures are genuinely verified against a real RSA keypair — only the JWKS
network fetch is stubbed — so a passing test is evidence about the verification
logic, not about a mock.
"""

from __future__ import annotations

import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from tests.conftest import TEST_ISSUER, requires_db

pytestmark = [requires_db]

PROTECTED = "/api/v1/sources"


class TestMissingAndMalformedTokens:
    async def test_missing_authorization_header_rejected(self, app_client):
        response = await app_client.get(PROTECTED)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "auth_required"

    async def test_bearer_scheme_required(self, app_client, make_token):
        token = make_token()
        response = await app_client.get(PROTECTED, headers={"Authorization": f"Basic {token}"})
        assert response.status_code == 401

    async def test_empty_bearer_token_rejected(self, app_client):
        response = await app_client.get(PROTECTED, headers={"Authorization": "Bearer "})
        assert response.status_code == 401

    async def test_garbage_token_rejected(self, app_client):
        response = await app_client.get(PROTECTED, headers={"Authorization": "Bearer not-a-jwt"})
        assert response.status_code == 401

    async def test_unauthenticated_response_carries_www_authenticate(self, app_client):
        """RFC 6750 requires this header on a 401 from a bearer resource."""
        response = await app_client.get(PROTECTED)
        assert response.headers.get("WWW-Authenticate") == "Bearer"


class TestSignatureVerification:
    async def test_token_signed_by_wrong_key_rejected(self, app_client, make_token):
        """A structurally perfect token signed by an attacker's key must fail."""
        attacker_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        attacker_pem = attacker_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode()

        token = make_token("user_attacker", key=attacker_pem)
        response = await app_client.get(PROTECTED, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401

    async def test_alg_none_rejected(self, app_client):
        """`alg: none` is the classic unsigned-token attack."""
        import jwt

        token = jwt.encode(
            {
                "iss": TEST_ISSUER,
                "sub": "user_attacker",
                "iat": int(time.time()),
                "exp": int(time.time()) + 3600,
            },
            key="",
            algorithm="none",
            headers={"kid": "test-key-1"},
        )
        response = await app_client.get(PROTECTED, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401

    async def test_unknown_kid_rejected(self, app_client, make_token):
        token = make_token(kid="attacker-supplied-kid")
        response = await app_client.get(PROTECTED, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401

    async def test_tampered_payload_rejected(self, app_client, make_token):
        """Changing the subject invalidates the signature."""
        import base64
        import json

        token = make_token("user_original")
        header_b64, payload_b64, signature = token.split(".")

        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded))
        claims["sub"] = "user_victim"
        tampered = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()

        response = await app_client.get(
            PROTECTED,
            headers={"Authorization": f"Bearer {header_b64}.{tampered}.{signature}"},
        )
        assert response.status_code == 401


class TestClaimValidation:
    async def test_expired_token_rejected(self, app_client, make_token):
        token = make_token(expires_in=-3600)
        response = await app_client.get(PROTECTED, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "auth_expired_token"

    async def test_wrong_issuer_rejected(self, app_client, make_token):
        token = make_token(issuer="https://evil.example.com")
        response = await app_client.get(PROTECTED, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "auth_untrusted_issuer"

    async def test_missing_subject_rejected(self, app_client, make_token):
        token = make_token(include_sub=False)
        response = await app_client.get(PROTECTED, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401

    async def test_valid_token_accepted(self, app_client, make_token):
        token = make_token("user_valid_subject")
        response = await app_client.get(PROTECTED, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200


class TestAudienceValidation:
    """Audience is enforced only when configured — documented in the security model."""

    async def test_wrong_audience_rejected_when_configured(
        self, make_token, jwks_document, db_connection, db_sessionmaker, tmp_path
    ):
        import httpx
        from asgi_lifespan import LifespanManager

        from app.core.auth import ClerkTokenVerifier
        from app.core.config import Environment, Settings
        from app.core.security import JWKSCache
        from app.db import session as session_module
        from app.main import create_app

        settings = Settings(
            env=Environment.test,
            clerk_issuer=TEST_ISSUER,
            clerk_jwks_url=f"{TEST_ISSUER}/.well-known/jwks.json",
            clerk_audience="aura-api",
            storage_root=tmp_path / "storage",
        )
        app = create_app(settings)
        session_module._engine = db_connection.engine
        session_module._sessionmaker = db_sessionmaker

        class StubCache(JWKSCache):
            def __init__(self) -> None:
                super().__init__("https://stub.invalid/jwks.json")

            async def _fetch(self):  # type: ignore[no-untyped-def]
                return jwks_document

        app.state.token_verifier = ClerkTokenVerifier(settings, StubCache())
        async with LifespanManager(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                wrong = make_token("user_x", audience="some-other-api")
                response = await client.get(PROTECTED, headers={"Authorization": f"Bearer {wrong}"})
                assert response.status_code == 401
                assert response.json()["error"]["code"] == "auth_invalid_audience"

                right = make_token("user_x", audience="aura-api")
                ok = await client.get(PROTECTED, headers={"Authorization": f"Bearer {right}"})
                assert ok.status_code == 200


class TestIdentityIsNeverTakenFromRequestBody:
    """Phase 0 SEC-01: Cook_GPT read the tenant from a form/JSON field."""

    async def test_owner_id_in_body_is_rejected_outright(self, app_client, auth_headers):
        """`extra="forbid"` turns an attempt to supply ownership into a 422."""
        response = await app_client.post(
            PROTECTED,
            headers=auth_headers("user_real"),
            json={
                "title": "Attempt",
                "source_type": "other",
                "owner_id": "00000000-0000-0000-0000-000000000000",
            },
        )
        assert response.status_code == 422

    async def test_user_field_in_body_does_not_authenticate(self, app_client):
        """A Cook_GPT-style request with no token gets 401, not access."""
        response = await app_client.post(
            PROTECTED,
            json={"title": "No token", "source_type": "other", "user": "user_abc"},
        )
        assert response.status_code == 401


class TestFailClosedWhenUnconfigured:
    async def test_protected_route_returns_503_without_clerk_config(
        self, db_connection, db_sessionmaker, tmp_path
    ):
        """Phase 0 SEC-01 inverted: no auth config means no access, not open access."""
        import httpx
        from asgi_lifespan import LifespanManager

        from app.core.config import Environment, Settings
        from app.db import session as session_module
        from app.main import create_app

        settings = Settings(
            env=Environment.test, clerk_issuer="", storage_root=tmp_path / "storage"
        )
        assert settings.auth_configured is False

        app = create_app(settings)
        session_module._engine = db_connection.engine
        session_module._sessionmaker = db_sessionmaker

        async with LifespanManager(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                response = await client.get(PROTECTED)
                assert response.status_code == 503
                assert response.json()["error"]["code"] == "auth_not_configured"
