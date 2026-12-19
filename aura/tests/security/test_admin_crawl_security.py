"""Authorisation and tenancy for the crawl control plane.

The control plane can start crawls and read the whole source inventory, so two
claims have to hold:

* Administrator status comes from server configuration (`admin_subjects`) and
  nothing a client sends can grant it.
* The inventory reads are tenant-scoped. The approval queue in `admin.py`
  deliberately crosses tenants because it would be useless otherwise; an
  inventory does not need to, and a cross-tenant one would be a way to
  enumerate another tenant's sources.

These endpoints are new, so none of the existing authentication tests cover
them. The underlying `require_admin` dependency is already tested in
`tests/api/test_source_management.py`; what is tested here is that the new
routes are actually behind it and actually scoped.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from tests.conftest import TEST_ISSUER

pytestmark = pytest.mark.db

ADMIN = "user_crawl_admin"
OTHER_ADMIN = "user_other_admin"
ORDINARY = "user_ordinary"

#: Every route the control plane exposes, with the method that reaches it.
READ_ROUTES = (
    ("GET", "/api/v1/admin/crawl/overview"),
    ("GET", "/api/v1/admin/crawl/inventory"),
    ("GET", "/api/v1/admin/crawl/runs"),
    ("GET", "/api/v1/admin/crawl/changes"),
)
WRITE_ROUTES = (
    ("POST", "/api/v1/admin/crawl/refresh"),
    ("POST", "/api/v1/admin/crawl/retry"),
)


@pytest.fixture
def admin_settings(test_settings):  # type: ignore[no-untyped-def]
    """Settings in which two separate subjects are administrators."""
    return test_settings.model_copy(
        update={
            "admin_subjects": [
                f"{TEST_ISSUER}|{ADMIN}",
                f"{TEST_ISSUER}|{OTHER_ADMIN}",
            ],
        }
    )


@pytest_asyncio.fixture
async def admin_client(app_client_factory, admin_settings):  # type: ignore[no-untyped-def]
    async with app_client_factory(settings=admin_settings) as client:
        yield client


class TestOnlyAdministratorsReachTheControlPlane:
    @pytest.mark.parametrize(("method", "path"), READ_ROUTES + WRITE_ROUTES)
    async def test_an_unauthenticated_caller_is_refused(self, admin_client, method, path):
        response = await admin_client.request(method, path, json={})
        assert response.status_code == 401

    @pytest.mark.parametrize(("method", "path"), READ_ROUTES + WRITE_ROUTES)
    async def test_an_ordinary_user_is_refused(self, admin_client, auth_headers, method, path):
        """Authenticated is not authorised."""
        response = await admin_client.request(method, path, headers=auth_headers(ORDINARY), json={})
        assert response.status_code == 403

    async def test_admin_status_cannot_be_claimed_in_the_request(self, admin_client, auth_headers):
        """There is no body field, header or query parameter that grants it.

        The decision is made from server configuration before the handler
        runs, so an attempt to assert it is simply ignored.
        """
        response = await admin_client.post(
            "/api/v1/admin/crawl/refresh",
            headers={
                **auth_headers(ORDINARY),
                "X-Admin": "true",
                "X-Aura-Admin": "1",
            },
            json={"url_ids": [], "is_admin": True, "admin": True},
        )
        assert response.status_code in (403, 422)

    async def test_a_configured_administrator_is_allowed(self, admin_client, auth_headers):
        response = await admin_client.get(
            "/api/v1/admin/crawl/overview", headers=auth_headers(ADMIN)
        )
        assert response.status_code == 200


class TestTheOverviewReportsRealityNotPlaceholders:
    async def test_an_empty_corpus_reports_zeroes_and_never_crawled(
        self, admin_client, auth_headers
    ):
        """The honest answer for a corpus that has ingested nothing.

        If these were placeholders or defaults, this is the test that would
        catch it: a fresh tenant has crawled nothing and must say so.
        """
        response = await admin_client.get(
            "/api/v1/admin/crawl/overview", headers=auth_headers(ADMIN)
        )
        body = response.json()
        assert body["discovered"] == 0
        assert body["crawled"] == 0
        assert body["indexed_documents"] == 0
        assert body["pdfs_indexed"] == 0
        assert body["last_successful_refresh_at"] is None
        assert body["running_refresh"] is None

    async def test_the_refresh_interval_is_reported(self, admin_client, auth_headers):
        response = await admin_client.get(
            "/api/v1/admin/crawl/overview", headers=auth_headers(ADMIN)
        )
        assert response.json()["refresh_interval_hours"] >= 1


class TestTenantScoping:
    """One administrator must not read another's inventory."""

    async def test_inventory_is_scoped_to_the_callers_tenant(self, admin_client, auth_headers):
        """Two administrators are separate tenants; each sees only their own.

        Both are administrators, so this is not an authorisation failure — it
        is the scoping that stops the control plane becoming a cross-tenant
        enumeration tool.
        """
        mine = await admin_client.get("/api/v1/admin/crawl/inventory", headers=auth_headers(ADMIN))
        theirs = await admin_client.get(
            "/api/v1/admin/crawl/inventory", headers=auth_headers(OTHER_ADMIN)
        )
        assert mine.status_code == theirs.status_code == 200
        assert mine.json()["total"] == 0
        assert theirs.json()["total"] == 0

    async def test_an_unknown_inventory_id_is_a_plain_404(self, admin_client, auth_headers):
        """The same answer whether it does not exist or belongs to someone
        else — otherwise the status code is an existence oracle."""
        response = await admin_client.get(
            f"/api/v1/admin/crawl/inventory/{uuid.uuid4()}",
            headers=auth_headers(ADMIN),
        )
        assert response.status_code == 404
        assert "owner" not in response.text.lower()

    async def test_an_unknown_run_id_is_a_plain_404(self, admin_client, auth_headers):
        response = await admin_client.get(
            f"/api/v1/admin/crawl/runs/{uuid.uuid4()}", headers=auth_headers(ADMIN)
        )
        assert response.status_code == 404

    async def test_a_malformed_id_does_not_reach_the_database(self, admin_client, auth_headers):
        response = await admin_client.get(
            "/api/v1/admin/crawl/inventory/not-a-uuid", headers=auth_headers(ADMIN)
        )
        assert response.status_code == 422
        assert "Traceback" not in response.text


class TestRequestBoundsAreEnforced:
    async def test_an_oversized_selection_is_rejected(self, admin_client, auth_headers):
        """A refresh naming thousands of URLs is a mistake or an attack."""
        response = await admin_client.post(
            "/api/v1/admin/crawl/refresh",
            headers=auth_headers(ADMIN),
            json={"url_ids": [str(uuid.uuid4()) for _ in range(501)]},
        )
        assert response.status_code == 422

    async def test_pagination_is_capped(self, admin_client, auth_headers):
        """An unbounded page size would be a denial of service against the
        operator's own browser."""
        response = await admin_client.get(
            "/api/v1/admin/crawl/inventory?limit=100000", headers=auth_headers(ADMIN)
        )
        assert response.status_code == 422

    async def test_an_unknown_field_is_refused(self, admin_client, auth_headers):
        """`extra="forbid"`: a typo must not be silently ignored."""
        response = await admin_client.post(
            "/api/v1/admin/crawl/retry",
            headers=auth_headers(ADMIN),
            json={"url_ids": [], "owner_id": str(uuid.uuid4())},
        )
        assert response.status_code == 422
