"""Importing an officially supplied document as a source version.

Two claims are under test, and the rest of the file exists to support them.

1. **The import route does not bypass approval.** It performs no fetch, so the
   crawl allowlist cannot constrain it; the gate that remains is that the
   source is APPROVED and active, plus administrator identity. A test here
   attacks that from the owner's side, because the owner is exactly who would
   want to push content into their own source without review.

2. **Re-importing the same file creates nothing.** An operator handed a pack of
   PDFs will re-run it — after a partial failure, or next quarter when most
   files are unchanged. If that produced a second document and a second
   version per file, the corpus would double and the duplicate chunks would
   compete with each other at retrieval time.

The job queue is `inline` under test, so the pipeline really runs and a version
really is promoted. That is deliberate: asserting only on the HTTP response
would prove the version row was written, not that it ever became usable.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from sqlalchemy import select

from app.db.models import ApprovalStatus, Document, Source, SourceVersion, VersionStatus
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = [requires_db]

OWNER = "user_import_owner"
ADMIN = "user_import_admin"

ALLOWLISTED_URL = "https://www.aubank.in/fees"


@pytest.fixture
def allowlist_file(tmp_path):  # type: ignore[no-untyped-def]
    path = tmp_path / "approved_sources.yaml"
    path.write_text(
        "approved_sources:\n  - domain: www.aubank.in\n    include_subdomains: false\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def admin_settings(test_settings, allowlist_file):  # type: ignore[no-untyped-def]
    return test_settings.model_copy(
        update={
            "admin_subjects": [f"{TEST_ISSUER}|{ADMIN}"],
            "crawl_allowlist_path": allowlist_file,
        }
    )


@pytest.fixture
def html_export(tmp_path):  # type: ignore[no-untyped-def]
    """A saved-page export of the kind a bank actually hands over."""
    path = tmp_path / "fees-and-charges.html"
    path.write_text(
        "<!doctype html><html><head><title>Fees and Charges</title></head>"
        "<body><main><h1>Fees and Charges</h1>"
        "<p>The debit card annual fee is Rs 199 plus applicable taxes.</p>"
        "<p>No charge applies for the first year on salary accounts.</p>"
        "</main></body></html>",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def revised_html_export(tmp_path):  # type: ignore[no-untyped-def]
    path = tmp_path / "fees-and-charges-revised.html"
    path.write_text(
        "<!doctype html><html><head><title>Fees and Charges</title></head>"
        "<body><main><h1>Fees and Charges</h1>"
        "<p>The debit card annual fee is Rs 249 plus applicable taxes.</p>"
        "</main></body></html>",
        encoding="utf-8",
    )
    return path


async def _approved_source(client, auth_headers, *, url=ALLOWLISTED_URL):  # type: ignore[no-untyped-def]
    """Register as the owner, then approve as the administrator."""
    created = await client.post(
        "/api/v1/sources",
        headers=auth_headers(OWNER),
        json={"title": "Fee schedule", "source_type": "web_page", "canonical_url": url},
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    approved = await client.post(
        f"/api/v1/admin/sources/{source_id}/approval",
        headers=auth_headers(ADMIN),
        json={"approval_status": "approved"},
    )
    assert approved.status_code == 200, approved.text
    return source_id


async def _pending_source(client, auth_headers):  # type: ignore[no-untyped-def]
    created = await client.post(
        "/api/v1/sources",
        headers=auth_headers(OWNER),
        json={
            "title": "Unreviewed",
            "source_type": "web_page",
            "canonical_url": ALLOWLISTED_URL,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["approval_status"] == ApprovalStatus.PENDING.value
    return created.json()["id"]


def _upload(path, *, mime, **form):  # type: ignore[no-untyped-def]
    files = {"file": (path.name, path.read_bytes(), mime)}
    data = {"supplied_by": "AU Bank corpus team", **form}
    return files, data


class TestOnlyAdministratorsMayImport:
    async def test_the_source_owner_cannot_import_into_their_own_source(
        self, app_client_factory, auth_headers, admin_settings, html_export
    ):  # type: ignore[no-untyped-def]
        """The attack this endpoint most needs to resist.

        The owner registered the source and controls its URL. If they could
        also supply its content, "approved source" would mean nothing — the
        reviewed URL would be decoration over whatever the owner uploaded.
        """
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(html_export, mime="text/html")

            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(OWNER),
                files=files,
                data=data,
            )
            assert response.status_code == 403, response.text

            versions = await client.get(
                f"/api/v1/sources/{source_id}/versions", headers=auth_headers(OWNER)
            )
            assert versions.json()["total"] == 0

    async def test_an_unauthenticated_caller_cannot_import(
        self, app_client_factory, auth_headers, admin_settings, html_export
    ):  # type: ignore[no-untyped-def]
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(html_export, mime="text/html")
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import", files=files, data=data
            )
            assert response.status_code == 401

    async def test_importing_into_an_unapproved_source_is_refused(
        self, app_client_factory, auth_headers, admin_settings, html_export
    ):  # type: ignore[no-untyped-def]
        """Administrator identity alone is not enough; the source needs review.

        Without this, an administrator could put content into a source nobody
        had approved simply by uploading rather than crawling.
        """
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _pending_source(client, auth_headers)
            files, data = _upload(html_export, mime="text/html")

            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 409, response.text
            assert "approval status" in response.json()["error"]["message"]

    async def test_a_missing_source_is_not_distinguishable_as_another_tenants(
        self, app_client_factory, auth_headers, admin_settings, html_export
    ):  # type: ignore[no-untyped-def]
        async with app_client_factory(settings=admin_settings) as client:
            files, data = _upload(html_export, mime="text/html")
            response = await client.post(
                f"/api/v1/admin/sources/{uuid.uuid4()}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 404


class TestImportCreatesAVersion:
    async def test_an_html_export_becomes_version_one_and_is_promoted(
        self, app_client_factory, auth_headers, admin_settings, html_export, db_session
    ):  # type: ignore[no-untyped-def]
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(
                html_export,
                mime="text/html",
                delivery_method="html_export",
                supply_reference="CORPUS-2026-001",
                effective_date="2026-04-01",
            )

            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["outcome"] == "versioned"
            assert body["version_number"] == 1
            assert body["document_id"] is not None
            assert body["job_id"] is not None
            assert body["effective_date"] == "2026-04-01"
            assert body["replaces_version"] is None

            # The inline queue ran the pipeline, so the version should now be
            # live. Asserting on the HTTP body alone would only prove a row
            # was written, not that it ever became usable.
            versions = await client.get(
                f"/api/v1/sources/{source_id}/versions", headers=auth_headers(OWNER)
            )
            assert versions.json()["total"] == 1
            version = versions.json()["items"][0]
            assert version["status"] == VersionStatus.ACTIVE.value
            assert version["effective_date"] == "2026-04-01"
            assert version["title"] == "Fees and Charges"
            # No HTTP exchange happened, so no HTTP status is invented.
            assert version["http_status"] is None

            status = await client.get(
                f"/api/v1/documents/{body['document_id']}/status",
                headers=auth_headers(OWNER),
            )
            assert status.json()["chunk_count"] > 0
            assert status.json()["source_version_id"] == version["id"]

    async def test_the_response_never_claims_the_version_is_already_live(
        self, app_client_factory, auth_headers, admin_settings, html_export
    ):  # type: ignore[no-untyped-def]
        """The import response is about a queued job, so it reports no status.

        Fields such as `indexed` or `active` would be a claim about work that
        has not necessarily happened. The caller is pointed at the status
        endpoints instead.
        """
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(html_export, mime="text/html")
            body = (
                await client.post(
                    f"/api/v1/admin/sources/{source_id}/import",
                    headers=auth_headers(ADMIN),
                    files=files,
                    data=data,
                )
            ).json()

            # No field asserts a finished state. `outcome` describes what the
            # request did, not what the pipeline will conclude.
            assert "indexed" not in body
            assert "active" not in body
            assert "status" not in body
            assert body["outcome"] == "versioned"
            # And the message says so in words, rather than implying success.
            assert "only after" in body["message"]

    async def test_provenance_is_persisted_on_the_version(
        self, app_client_factory, auth_headers, admin_settings, html_export, db_session
    ):  # type: ignore[no-untyped-def]
        """Where the file came from has to survive, or the citation is a guess."""
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(
                html_export,
                mime="text/html",
                delivery_method="data_feed",
                supply_reference="TICKET-4412",
                retrieved_at="2026-03-15T09:30:00+00:00",
            )
            await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )

        row = (
            await db_session.execute(
                select(SourceVersion).where(SourceVersion.source_id == uuid.UUID(source_id))
            )
        ).scalar_one()
        metadata = row.version_metadata
        assert metadata["delivery"] == "import"
        assert metadata["delivery_method"] == "data_feed"
        assert metadata["supplied_by"] == "AU Bank corpus team"
        assert metadata["supply_reference"] == "TICKET-4412"
        # The date the bank produced it, kept separately from when we loaded it.
        assert metadata["retrieved_at"].startswith("2026-03-15")
        assert metadata["imported_at"] != metadata["retrieved_at"]
        assert row.fetched_url == ALLOWLISTED_URL

    async def test_a_supplied_pdf_is_imported_and_hashed_by_its_bytes(
        self, app_client_factory, auth_headers, admin_settings, synthetic_pdf
    ):  # type: ignore[no-untyped-def]
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(
                synthetic_pdf, mime="application/pdf", delivery_method="pdf_package"
            )
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 200, response.text
            assert response.json()["outcome"] == "versioned"
            # Raw-byte hashing: a published artefact has no boilerplate to
            # normalise away, and the hash must equal the file's own sha256.
            import hashlib

            assert (
                response.json()["content_hash"]
                == hashlib.sha256(synthetic_pdf.read_bytes()).hexdigest()
            )


class TestTheJsonBodyCeilingDoesNotApplyHere:
    """The import route is an upload, and was being measured as if it were JSON.

    `request_context` in `app/main.py` rejects any body over
    `max_request_bytes` before routing, and exempts the upload routes because
    they enforce their own, larger `max_upload_bytes`. That exemption listed
    `POST /documents` only, so the authorised-content path — the one a bank's
    own PDFs arrive through — inherited the 1 MB JSON ceiling.

    The symptom was a 413 with "Request body is too large." on a 4.3 MB
    schedule of charges, from a route that would have accepted 25 MB. Nothing
    caught it because every document imported before then was under 1 MB.
    """

    @pytest.fixture
    def tiny_ceiling_settings(self, admin_settings):  # type: ignore[no-untyped-def]
        # A real ceiling, just a small one, so the test does not have to build
        # a megabyte to cross it. The upload ceiling stays where it is, which
        # is the whole point: the two limits are different and the route must
        # be measured against its own.
        return admin_settings.model_copy(update={"max_request_bytes": 4096})

    @pytest.fixture
    def oversized_export(self, tmp_path):  # type: ignore[no-untyped-def]
        """Comfortably over 4 KB, nowhere near `max_upload_bytes`."""
        filler = "<p>Service charges are revised with effect from April.</p>" * 400
        path = tmp_path / "large-fee-schedule.html"
        path.write_text(
            "<!doctype html><html><head><title>Schedule of Charges</title></head>"
            f"<body><main><h1>Schedule of Charges</h1>{filler}"
            "<p>The debit card annual fee is Rs 199 plus applicable taxes.</p>"
            "</main></body></html>",
            encoding="utf-8",
        )
        assert path.stat().st_size > 4096
        return path

    async def test_a_document_over_the_json_ceiling_is_still_imported(
        self, app_client_factory, auth_headers, tiny_ceiling_settings, oversized_export
    ):  # type: ignore[no-untyped-def]
        async with app_client_factory(settings=tiny_ceiling_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(oversized_export, mime="text/html", delivery_method="html_export")
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 200, response.text
            assert response.json()["outcome"] == "versioned"

    async def test_an_oversized_json_body_is_still_refused(
        self, app_client_factory, auth_headers, tiny_ceiling_settings
    ):  # type: ignore[no-untyped-def]
        """The exemption must not have widened into a hole.

        Without this, broadening the match would be indistinguishable from
        removing the guard.
        """
        async with app_client_factory(settings=tiny_ceiling_settings) as client:
            response = await client.post(
                "/api/v1/sources",
                headers=auth_headers(OWNER),
                json={
                    "title": "x" * 8192,
                    "source_type": "web_page",
                    "canonical_url": ALLOWLISTED_URL,
                },
            )
            assert response.status_code == 413, response.text


class TestReimportingDoesNotDuplicate:
    async def test_the_same_file_twice_produces_one_version_and_one_document(
        self, app_client_factory, auth_headers, admin_settings, html_export, db_session
    ):  # type: ignore[no-untyped-def]
        """The property that makes re-running a supplied pack safe."""
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)

            first = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                **dict(zip(("files", "data"), _upload(html_export, mime="text/html"), strict=True)),
            )
            assert first.json()["outcome"] == "versioned"

            second = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                **dict(zip(("files", "data"), _upload(html_export, mime="text/html"), strict=True)),
            )
            assert second.status_code == 200, second.text
            assert second.json()["outcome"] == "unchanged"
            assert second.json()["document_id"] is None
            assert second.json()["job_id"] is None

            versions = await client.get(
                f"/api/v1/sources/{source_id}/versions", headers=auth_headers(OWNER)
            )
            assert versions.json()["total"] == 1

        documents = (
            (
                await db_session.execute(
                    select(Document).where(Document.source_id == uuid.UUID(source_id))
                )
            )
            .scalars()
            .all()
        )
        assert len(documents) == 1

    async def test_changed_content_opens_a_second_version_and_supersedes_the_first(
        self,
        app_client_factory,
        auth_headers,
        admin_settings,
        html_export,
        revised_html_export,
    ):  # type: ignore[no-untyped-def]
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            for path in (html_export, revised_html_export):
                files, data = _upload(path, mime="text/html")
                response = await client.post(
                    f"/api/v1/admin/sources/{source_id}/import",
                    headers=auth_headers(ADMIN),
                    files=files,
                    data=data,
                )
                assert response.status_code == 200, response.text

            assert response.json()["version_number"] == 2
            assert response.json()["replaces_version"] == 1

            versions = (
                await client.get(
                    f"/api/v1/sources/{source_id}/versions", headers=auth_headers(OWNER)
                )
            ).json()["items"]
            by_number = {item["version_number"]: item for item in versions}
            assert by_number[2]["status"] == VersionStatus.ACTIVE.value
            # The old version is kept, not deleted: a citation to it must stay
            # resolvable after the content moves on.
            assert by_number[1]["status"] == VersionStatus.SUPERSEDED.value
            assert by_number[1]["superseded_at"] is not None


class TestSuppliedBytesAreStillUntrusted:
    async def test_an_executable_renamed_as_a_pdf_is_rejected(
        self, app_client_factory, auth_headers, admin_settings, tmp_path
    ):  # type: ignore[no-untyped-def]
        """ "Officially supplied" describes the sender, not the bytes."""
        planted = tmp_path / "rates.pdf"
        planted.write_bytes(b"MZ\x90\x00" + b"\x00" * 64)

        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(planted, mime="application/pdf")
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 415, response.text

            versions = await client.get(
                f"/api/v1/sources/{source_id}/versions", headers=auth_headers(OWNER)
            )
            assert versions.json()["total"] == 0

    async def test_an_unsupported_file_type_is_rejected(
        self, app_client_factory, auth_headers, admin_settings, tmp_path
    ):  # type: ignore[no-untyped-def]
        path = tmp_path / "corpus.exe"
        path.write_bytes(b"MZ\x90\x00")
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(path, mime="application/octet-stream")
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 415

    async def test_an_empty_file_is_rejected(
        self, app_client_factory, auth_headers, admin_settings, tmp_path
    ):  # type: ignore[no-untyped-def]
        path = tmp_path / "empty.html"
        path.write_bytes(b"")
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(path, mime="text/html")
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 422, response.text

    async def test_html_with_no_extractable_text_does_not_open_a_version(
        self, app_client_factory, auth_headers, admin_settings, tmp_path
    ):  # type: ignore[no-untyped-def]
        """A navigation-only export is not content, and must not become one."""
        path = tmp_path / "shell.html"
        path.write_text("<!doctype html><html><body></body></html>", encoding="utf-8")
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(path, mime="text/html")
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 422, response.text
            versions = await client.get(
                f"/api/v1/sources/{source_id}/versions", headers=auth_headers(OWNER)
            )
            assert versions.json()["total"] == 0

    async def test_a_non_url_origin_is_rejected_rather_than_stored_as_provenance(
        self, app_client_factory, auth_headers, admin_settings, html_export
    ):  # type: ignore[no-untyped-def]
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(
                html_export, mime="text/html", origin_url="see the attached email"
            )
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 422, response.text


class TestImportRespectsTenantOwnership:
    """An administrator imports *into a tenant*, not into their own account.

    The administrator is acting on someone else's source, so the content must
    belong to that source's owner. Getting this backwards would quietly move
    every supplied document into the administrator's tenant, where the owner
    could not read it and the administrator would accumulate a private copy
    of every tenant's corpus.
    """

    async def test_the_document_belongs_to_the_source_owner_not_the_administrator(
        self, app_client_factory, auth_headers, admin_settings, html_export, db_session
    ):  # type: ignore[no-untyped-def]
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(html_export, mime="text/html")
            body = (
                await client.post(
                    f"/api/v1/admin/sources/{source_id}/import",
                    headers=auth_headers(ADMIN),
                    files=files,
                    data=data,
                )
            ).json()
            document_id = body["document_id"]

            # The owner can read it.
            owner_view = await client.get(
                f"/api/v1/documents/{document_id}", headers=auth_headers(OWNER)
            )
            assert owner_view.status_code == 200, owner_view.text

            # The administrator cannot, through the ordinary document API.
            # Administrator status grants approval and import authority, not a
            # standing read of every tenant's content.
            admin_view = await client.get(
                f"/api/v1/documents/{document_id}", headers=auth_headers(ADMIN)
            )
            assert admin_view.status_code == 404

            # And neither can an unrelated tenant.
            stranger = await client.get(
                f"/api/v1/documents/{document_id}", headers=auth_headers("user_unrelated_tenant")
            )
            assert stranger.status_code == 404

        row = (
            await db_session.execute(select(Document).where(Document.id == uuid.UUID(document_id)))
        ).scalar_one()
        source = (
            await db_session.execute(select(Source).where(Source.id == uuid.UUID(source_id)))
        ).scalar_one()
        assert row.owner_id == source.owner_id
        # Composite FKs make a cross-tenant pairing unrepresentable; this
        # asserts the row we actually wrote, not just the schema's promise.
        assert row.source_version_id is not None


class TestHTMLIsImportOnly:
    """Accepting HTML exports must not widen the ordinary upload surface.

    Crawled HTML has cleared the approved-source allowlist. Supplied HTML has
    cleared an administrator and an approved source. A page uploaded to
    `POST /documents` by any authenticated user has cleared nothing, and the
    import feature is not a reason to start accepting one.
    """

    async def test_an_ordinary_upload_still_rejects_html(
        self, app_client_factory, auth_headers, admin_settings, html_export
    ):  # type: ignore[no-untyped-def]
        async with app_client_factory(settings=admin_settings) as client:
            response = await client.post(
                "/api/v1/documents",
                headers=auth_headers(OWNER),
                files={"file": (html_export.name, html_export.read_bytes(), "text/html")},
            )
            assert response.status_code == 415, response.text

    async def test_the_same_file_is_accepted_on_the_import_route(
        self, app_client_factory, auth_headers, admin_settings, html_export
    ):  # type: ignore[no-untyped-def]
        """The pair above and below is the whole claim: same bytes, two answers."""
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(html_export, mime="text/html")
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 200, response.text

    def test_the_two_accepted_sets_differ_only_by_html(self):  # type: ignore[no-untyped-def]
        from app.services.upload_validation import IMPORT_EXTENSIONS, SUPPORTED_EXTENSIONS

        assert {".html", ".htm"} == IMPORT_EXTENSIONS - SUPPORTED_EXTENSIONS
        assert not SUPPORTED_EXTENSIONS - IMPORT_EXTENSIONS


class TestImportIsNotRecordedAsACrawl:
    async def test_importing_writes_no_crawl_run(
        self, app_client_factory, auth_headers, admin_settings, html_export
    ):  # type: ignore[no-untyped-def]
        """A crawl run means "we fetched this URL and the server said X".

        An import contacted no server. Recording one would put invented HTTP
        outcomes into the crawl statistics an operator reads to decide whether
        a source is healthy.
        """
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(html_export, mime="text/html")
            await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )

            jobs = await client.get(
                f"/api/v1/sources/{source_id}/jobs", headers=auth_headers(OWNER)
            )
            assert jobs.json()["total"] == 0


class TestOperatorDatesWinOverParsedOnes:
    async def test_a_stated_effective_date_overrides_what_the_parser_found(
        self, app_client_factory, auth_headers, admin_settings, tmp_path, db_session
    ):  # type: ignore[no-untyped-def]
        """The operator is reading the covering note; the parser is guessing."""
        path = tmp_path / "dated.html"
        path.write_text(
            "<!doctype html><html><head><title>Charges</title></head><body><main>"
            "<p>These charges are effective from 01 January 2026.</p>"
            "<p>The locker rental is Rs 1500 per year.</p>"
            "</main></body></html>",
            encoding="utf-8",
        )
        async with app_client_factory(settings=admin_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(path, mime="text/html", effective_date="2026-07-01")
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )
            assert response.status_code == 200, response.text
            assert response.json()["effective_date"] == "2026-07-01"

        row = (
            await db_session.execute(
                select(SourceVersion).where(SourceVersion.source_id == uuid.UUID(source_id))
            )
        ).scalar_one()
        assert row.effective_date == date(2026, 7, 1)


class TestTheImportPathDoesNotDependOnALocalDisk:
    """The same import, run against object storage instead of a filesystem.

    `importing.py` used to read its bytes back through `open_path(...)`, a
    method only a filesystem can answer. That one call made the whole supplied-
    document route require a local disk, and it would have failed in a
    deployment using S3 — not at startup, but at the moment an operator
    uploaded a pack of PDFs.

    The S3 client here is a stub, so this is evidence that the *seam* holds,
    not that AWS works. Nothing in this repository has been run against a real
    bucket; see `storage/s3.py`.
    """

    @pytest.fixture
    def s3_settings(self, admin_settings, monkeypatch):  # type: ignore[no-untyped-def]
        from app.services.storage.s3 import S3Storage
        from tests.unit.test_storage_backends import StubS3Client

        # One bucket, shared by every `S3Storage` the app builds. Without
        # this the pipeline's own instance gets a fresh, empty stub and the
        # extraction fails for reasons that have nothing to do with the code
        # under test.
        bucket = StubS3Client()
        monkeypatch.setattr(S3Storage, "_build_client", staticmethod(lambda region: bucket))
        return admin_settings.model_copy(
            update={"storage_backend": "s3", "s3_bucket": "aura-test-bucket"}
        )

    async def test_a_supplied_pdf_imports_identically_on_s3(
        self, app_client_factory, auth_headers, s3_settings, synthetic_pdf
    ):  # type: ignore[no-untyped-def]
        import hashlib

        async with app_client_factory(settings=s3_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            files, data = _upload(
                synthetic_pdf, mime="application/pdf", delivery_method="pdf_package"
            )
            response = await client.post(
                f"/api/v1/admin/sources/{source_id}/import",
                headers=auth_headers(ADMIN),
                files=files,
                data=data,
            )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["outcome"] == "versioned"
        # The same digest the local backend produces for the same bytes, which
        # is what stops one document acquiring two version histories depending
        # on where it was stored.
        assert body["content_hash"] == hashlib.sha256(synthetic_pdf.read_bytes()).hexdigest()

    async def test_re_importing_on_s3_still_creates_nothing(
        self, app_client_factory, auth_headers, s3_settings, synthetic_pdf
    ):  # type: ignore[no-untyped-def]
        """The incremental path is the one an operator actually re-runs."""
        async with app_client_factory(settings=s3_settings) as client:
            source_id = await _approved_source(client, auth_headers)
            for _ in range(2):
                files, data = _upload(
                    synthetic_pdf, mime="application/pdf", delivery_method="pdf_package"
                )
                response = await client.post(
                    f"/api/v1/admin/sources/{source_id}/import",
                    headers=auth_headers(ADMIN),
                    files=files,
                    data=data,
                )
                assert response.status_code == 200, response.text
            assert response.json()["outcome"] == "unchanged"
