"""Health endpoint tests.

Phase 0 noted Cook_GPT's `/` reported healthy while the service was entirely
unable to serve queries, because it checked only that the WSGI worker was alive.
These tests pin the liveness/readiness split and the dependency checks.
"""

from __future__ import annotations

from tests.conftest import requires_db

pytestmark = [requires_db]


class TestLiveness:
    async def test_liveness_returns_200(self, app_client):
        response = await app_client.get("/health/live")
        assert response.status_code == 200
        assert response.json()["status"] == "alive"

    async def test_liveness_requires_no_authentication(self, app_client):
        assert (await app_client.get("/health/live")).status_code == 200

    async def test_liveness_is_also_mounted_under_api_v1(self, app_client):
        assert (await app_client.get("/api/v1/health/live")).status_code == 200


class TestReadiness:
    async def test_readiness_reports_database_up(self, app_client):
        response = await app_client.get("/health/ready")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ready"
        assert body["checks"]["database"]["status"] == "up"

    async def test_readiness_verifies_pgvector(self, app_client):
        body = (await app_client.get("/health/ready")).json()
        assert body["checks"]["pgvector"]["status"] == "up"

    async def test_readiness_verifies_the_schema_is_at_the_expected_revision(self, app_client):
        body = (await app_client.get("/health/ready")).json()
        assert body["checks"]["migrations"]["status"] == "up"

    async def test_readiness_reports_optional_capabilities(self, app_client):
        """Optional capabilities are reported and never block the probe.

        `embeddings` is deliberately *not* asserted here: it is a required
        dependency with a real inference behind it, covered by
        `test_health_readiness.py`. This test used to assert
        `embeddings.dimension == 1024`, which passed whether or not the
        provider could embed anything.
        """
        body = (await app_client.get("/health/ready")).json()
        checks = body["checks"]
        assert checks["transcription"]["provider"] == "disabled"
        assert checks["ocr"]["provider"] == "disabled"
        assert checks["authentication"]["status"] == "configured"

    async def test_readiness_does_not_leak_connection_details(self, app_client):
        """No host, password or driver string may appear in the body."""
        raw = (await app_client.get("/health/ready")).text
        for secret in ("aura_local_dev_password", "asyncpg", "5433", "postgresql://"):
            assert secret not in raw


class TestResponseHeaders:
    async def test_correlation_id_header_present(self, app_client):
        response = await app_client.get("/health/live")
        assert response.headers.get("X-Correlation-ID")

    async def test_correlation_id_changes_per_request(self, app_client):
        first = (await app_client.get("/health/live")).headers["X-Correlation-ID"]
        second = (await app_client.get("/health/live")).headers["X-Correlation-ID"]
        assert first != second

    async def test_hardening_headers_present(self, app_client):
        response = await app_client.get("/health/live")
        assert response.headers.get("X-Content-Type-Options") == "nosniff"
        assert response.headers.get("Referrer-Policy") == "no-referrer"
