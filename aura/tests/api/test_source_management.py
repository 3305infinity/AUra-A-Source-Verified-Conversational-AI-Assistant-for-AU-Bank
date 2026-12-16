"""Source management endpoints and the administrative approval mechanism.

The security claim under test is narrow and specific: **an ordinary user cannot
approve their own source**. Several tests below exist only to attack that from
different directions — forging the field on create, calling the admin route
directly, and guessing another tenant's source id.

Administrator status comes from `settings.admin_subjects`, so a test grants it
by building settings, never by writing to the database. That is the mechanism
working as designed: if a test *could* grant admin by inserting a row, so could
an attacker with one SQL write.
"""

from __future__ import annotations

import uuid

import pytest

from app.db.models import ApprovalStatus
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = [requires_db]

OWNER = "user_source_owner"
OTHER = "user_other_tenant"
ADMIN = "user_the_admin"

ALLOWLISTED_URL = "https://www.aubank.in/rates"
OFF_ALLOWLIST_URL = "https://not-approved.example.org/rates"


@pytest.fixture
def allowlist_file(tmp_path):  # type: ignore[no-untyped-def]
    """An allowlist naming exactly one domain."""
    path = tmp_path / "approved_sources.yaml"
    path.write_text(
        "approved_sources:\n"
        "  - domain: www.aubank.in\n"
        "    include_subdomains: false\n"
        "    note: test fixture\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def admin_settings(test_settings, allowlist_file):  # type: ignore[no-untyped-def]
    """Settings in which ADMIN is an administrator and the allowlist is loaded."""
    return test_settings.model_copy(
        update={
            "admin_subjects": [f"{TEST_ISSUER}|{ADMIN}"],
            "crawl_allowlist_path": allowlist_file,
        }
    )


async def _create_source(client, auth_headers, subject, url=ALLOWLISTED_URL):  # type: ignore[no-untyped-def]
    response = await client.post(
        "/api/v1/sources",
        headers=auth_headers(subject),
        json={"title": "Rate card", "source_type": "web_page", "canonical_url": url},
    )
    assert response.status_code == 201, response.text
    return response.json()


class TestOrdinaryUsersCannotApprove:
    """The central privilege claim, attacked from several angles."""

    async def test_create_cannot_carry_an_approval_status(self, app_client, auth_headers):
        """Mass assignment: the field does not exist, so sending it is a 422."""
        response = await app_client.post(
            "/api/v1/sources",
            headers=auth_headers(OWNER),
            json={
                "title": "Self approved",
                "source_type": "web_page",
                "canonical_url": ALLOWLISTED_URL,
                "approval_status": "approved",
            },
        )
        assert response.status_code == 422

    async def test_non_admin_cannot_call_the_approval_endpoint(
        self, app_client_factory, auth_headers, admin_settings
    ):
        async with app_client_factory(settings=admin_settings) as client:
            source = await _create_source(client, auth_headers, OWNER)
            response = await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(OWNER),
                json={"approval_status": "approved"},
            )
            assert response.status_code == 403

            # And the source is still pending, not merely the response refused.
            after = await client.get(f"/api/v1/sources/{source['id']}", headers=auth_headers(OWNER))
            assert after.json()["approval_status"] == "pending"

    async def test_refusal_does_not_reveal_who_is_an_admin(
        self, app_client_factory, auth_headers, admin_settings
    ):
        """The 403 body must not name the admin list or hint at membership."""
        async with app_client_factory(settings=admin_settings) as client:
            source = await _create_source(client, auth_headers, OWNER)
            response = await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(OWNER),
                json={"approval_status": "approved"},
            )
            body = response.text.lower()
            assert ADMIN not in body
            assert "admin_subjects" not in body

    async def test_no_admins_configured_means_nobody_can_approve(self, app_client, auth_headers):
        """Default settings have an empty admin list, so the route is closed."""
        source = await _create_source(app_client, auth_headers, OWNER)
        response = await app_client.post(
            f"/api/v1/admin/sources/{source['id']}/approval",
            headers=auth_headers(ADMIN),
            json={"approval_status": "approved"},
        )
        assert response.status_code == 403

    async def test_non_admin_cannot_read_the_review_queue(
        self, app_client_factory, auth_headers, admin_settings
    ):
        async with app_client_factory(settings=admin_settings) as client:
            response = await client.get("/api/v1/admin/sources", headers=auth_headers(OWNER))
            assert response.status_code == 403


class TestAdminApproval:
    async def test_admin_approves_an_allowlisted_source(
        self, app_client_factory, auth_headers, admin_settings
    ):
        async with app_client_factory(settings=admin_settings) as client:
            source = await _create_source(client, auth_headers, OWNER)
            response = await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(ADMIN),
                json={"approval_status": "approved", "crawl_enabled": True},
            )
            assert response.status_code == 200, response.text
            assert response.json()["approval_status"] == "approved"
            assert response.json()["crawl_enabled"] is True

    async def test_approval_is_refused_for_a_url_off_the_allowlist(
        self, app_client_factory, auth_headers, admin_settings
    ):
        """Two independent controls: being an admin is not enough.

        The allowlist is a file the operator maintains, so a compromised admin
        account still cannot cause a fetch of an unlisted domain.
        """
        async with app_client_factory(settings=admin_settings) as client:
            source = await _create_source(client, auth_headers, OWNER, url=OFF_ALLOWLIST_URL)
            response = await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(ADMIN),
                json={"approval_status": "approved"},
            )
            assert response.status_code == 409
            assert "allowlist" in response.text.lower()

    async def test_rejection_needs_no_allowlist_entry(
        self, app_client_factory, auth_headers, admin_settings
    ):
        """Withdrawing permission must never be blocked by configuration."""
        async with app_client_factory(settings=admin_settings) as client:
            source = await _create_source(client, auth_headers, OWNER, url=OFF_ALLOWLIST_URL)
            response = await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(ADMIN),
                json={"approval_status": "rejected"},
            )
            assert response.status_code == 200
            assert response.json()["approval_status"] == "rejected"

    async def test_revoking_approval_also_disables_the_crawl(
        self, app_client_factory, auth_headers, admin_settings
    ):
        """A source that is no longer approved must stop being fetched."""
        async with app_client_factory(settings=admin_settings) as client:
            source = await _create_source(client, auth_headers, OWNER)
            await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(ADMIN),
                json={"approval_status": "approved", "crawl_enabled": True},
            )
            revoked = await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(ADMIN),
                json={"approval_status": "rejected", "crawl_enabled": True},
            )
            assert revoked.status_code == 200
            # crawl_enabled=True in the body is ignored on a rejection.
            assert revoked.json()["crawl_enabled"] is False

    async def test_pending_cannot_be_set_as_a_decision(
        self, app_client_factory, auth_headers, admin_settings
    ):
        async with app_client_factory(settings=admin_settings) as client:
            source = await _create_source(client, auth_headers, OWNER)
            response = await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(ADMIN),
                json={"approval_status": "pending"},
            )
            assert response.status_code == 422

    async def test_admin_with_the_right_subject_but_wrong_issuer_is_refused(
        self, app_client_factory, auth_headers, test_settings, allowlist_file
    ):
        """`issuer|subject`, not subject alone.

        Two identity providers can both mint `user_the_admin`; only the one
        named in the configuration is an administrator here.
        """
        settings = test_settings.model_copy(
            update={
                "admin_subjects": [f"https://other-tenant.example.com|{ADMIN}"],
                "crawl_allowlist_path": allowlist_file,
            }
        )
        async with app_client_factory(settings=settings) as client:
            source = await _create_source(client, auth_headers, OWNER)
            response = await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(ADMIN),
                json={"approval_status": "approved"},
            )
            assert response.status_code == 403


class TestCrawlEndpoint:
    async def test_crawl_is_refused_for_an_unapproved_source(self, app_client, auth_headers):
        """Refused before a job row exists, so no attempt is burned."""
        source = await _create_source(app_client, auth_headers, OWNER)
        response = await app_client.post(
            f"/api/v1/sources/{source['id']}/crawl", headers=auth_headers(OWNER)
        )
        assert response.status_code == 409
        assert "approval" in response.text.lower()

        jobs = await app_client.get(
            f"/api/v1/sources/{source['id']}/jobs", headers=auth_headers(OWNER)
        )
        assert jobs.json()["total"] == 0

    async def test_approved_source_can_be_queued(
        self, app_client_factory, auth_headers, admin_settings
    ):
        async with app_client_factory(settings=admin_settings) as client:
            source = await _create_source(client, auth_headers, OWNER)
            await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(ADMIN),
                json={"approval_status": "approved", "crawl_enabled": True},
            )
            response = await client.post(
                f"/api/v1/sources/{source['id']}/crawl", headers=auth_headers(OWNER)
            )
            assert response.status_code == 202, response.text
            assert response.json()["job_id"]

    async def test_crawling_another_tenants_source_is_a_404(
        self, app_client_factory, auth_headers, admin_settings
    ):
        """Not a 403 — existence must not leak across tenants."""
        async with app_client_factory(settings=admin_settings) as client:
            source = await _create_source(client, auth_headers, OWNER)
            response = await client.post(
                f"/api/v1/sources/{source['id']}/crawl", headers=auth_headers(OTHER)
            )
            assert response.status_code == 404

    async def test_crawling_an_unknown_source_is_a_404(self, app_client, auth_headers):
        response = await app_client.post(
            f"/api/v1/sources/{uuid.uuid4()}/crawl", headers=auth_headers(OWNER)
        )
        assert response.status_code == 404


class TestVersionsAndJobsEndpoints:
    async def test_versions_start_empty(self, app_client, auth_headers):
        source = await _create_source(app_client, auth_headers, OWNER)
        response = await app_client.get(
            f"/api/v1/sources/{source['id']}/versions", headers=auth_headers(OWNER)
        )
        assert response.status_code == 200
        assert response.json() == {"items": [], "total": 0, "limit": 50, "offset": 0}

    async def test_versions_of_another_tenants_source_are_a_404(self, app_client, auth_headers):
        source = await _create_source(app_client, auth_headers, OWNER)
        response = await app_client.get(
            f"/api/v1/sources/{source['id']}/versions", headers=auth_headers(OTHER)
        )
        assert response.status_code == 404

    async def test_jobs_of_another_tenants_source_are_a_404(self, app_client, auth_headers):
        source = await _create_source(app_client, auth_headers, OWNER)
        response = await app_client.get(
            f"/api/v1/sources/{source['id']}/jobs", headers=auth_headers(OTHER)
        )
        assert response.status_code == 404

    async def test_jobs_records_the_queued_crawl(
        self, app_client_factory, auth_headers, admin_settings
    ):
        async with app_client_factory(settings=admin_settings) as client:
            source = await _create_source(client, auth_headers, OWNER)
            await client.post(
                f"/api/v1/admin/sources/{source['id']}/approval",
                headers=auth_headers(ADMIN),
                json={"approval_status": "approved", "crawl_enabled": True},
            )
            await client.post(f"/api/v1/sources/{source['id']}/crawl", headers=auth_headers(OWNER))
            jobs = await client.get(
                f"/api/v1/sources/{source['id']}/jobs", headers=auth_headers(OWNER)
            )
            assert jobs.status_code == 200
            body = jobs.json()
            assert body["total"] == 1
            assert body["items"][0]["job_type"] == "source_crawl"
            assert body["items"][0]["attempts"] >= 0

    async def test_version_listing_never_exposes_a_storage_path(self, app_client, auth_headers):
        source = await _create_source(app_client, auth_headers, OWNER)
        response = await app_client.get(
            f"/api/v1/sources/{source['id']}/versions", headers=auth_headers(OWNER)
        )
        assert "storage_path" not in response.text
        assert "var/storage" not in response.text


class TestApprovalStatusEnumIsStable:
    def test_rejected_is_a_distinct_state(self):
        """Guards the schema validator above from an enum rename."""
        assert ApprovalStatus.PENDING.value == "pending"
        assert ApprovalStatus.APPROVED.value == "approved"
        assert ApprovalStatus.REJECTED.value == "rejected"
