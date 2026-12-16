"""Source and document CRUD tests."""

from __future__ import annotations

import io
import uuid

import pytest

from tests.conftest import requires_db

pytestmark = [requires_db]

USER = "user_crud_tester"


class TestSourceCrud:
    async def test_create_and_read_back(self, app_client, auth_headers):
        created = await app_client.post(
            "/api/v1/sources",
            headers=auth_headers(USER),
            json={
                "title": "AU Bank rate card",
                "source_type": "pdf_publication",
                "canonical_url": "https://example.com/rates.pdf",
            },
        )
        assert created.status_code == 201
        body = created.json()
        assert body["title"] == "AU Bank rate card"
        assert body["approval_status"] == "pending"

        fetched = await app_client.get(f"/api/v1/sources/{body['id']}", headers=auth_headers(USER))
        assert fetched.status_code == 200
        assert fetched.json()["id"] == body["id"]

    async def test_sources_default_to_pending_approval(self, app_client, auth_headers):
        """A bank-facing corpus must never self-approve."""
        response = await app_client.post(
            "/api/v1/sources",
            headers=auth_headers(USER),
            json={"title": "Unapproved", "source_type": "other"},
        )
        assert response.json()["approval_status"] == "pending"

    async def test_client_cannot_set_approval_status(self, app_client, auth_headers):
        response = await app_client.post(
            "/api/v1/sources",
            headers=auth_headers(USER),
            json={
                "title": "Self-approved",
                "source_type": "other",
                "approval_status": "approved",
            },
        )
        assert response.status_code == 422

    async def test_duplicate_url_rejected(self, app_client, auth_headers):
        payload = {
            "title": "First",
            "source_type": "web_page",
            "canonical_url": "https://example.com/dup",
        }
        first = await app_client.post("/api/v1/sources", headers=auth_headers(USER), json=payload)
        assert first.status_code == 201

        second = await app_client.post("/api/v1/sources", headers=auth_headers(USER), json=payload)
        assert second.status_code == 409

    async def test_blank_title_rejected(self, app_client, auth_headers):
        response = await app_client.post(
            "/api/v1/sources",
            headers=auth_headers(USER),
            json={"title": "   ", "source_type": "other"},
        )
        assert response.status_code == 422

    @pytest.mark.parametrize(
        "url",
        ["file:///etc/passwd", "javascript:alert(1)", "ftp://example.com/x"],
    )
    async def test_non_http_urls_rejected(self, app_client, auth_headers, url):
        response = await app_client.post(
            "/api/v1/sources",
            headers=auth_headers(USER),
            json={"title": "Bad scheme", "source_type": "web_page", "canonical_url": url},
        )
        assert response.status_code == 422

    async def test_unknown_source_returns_404(self, app_client, auth_headers):
        response = await app_client.get(
            f"/api/v1/sources/{uuid.uuid4()}", headers=auth_headers(USER)
        )
        assert response.status_code == 404

    async def test_pagination_shape(self, app_client, auth_headers):
        for i in range(3):
            await app_client.post(
                "/api/v1/sources",
                headers=auth_headers(USER),
                json={"title": f"Source {i}", "source_type": "other"},
            )
        response = await app_client.get(
            "/api/v1/sources?limit=2&offset=0", headers=auth_headers(USER)
        )
        body = response.json()
        assert len(body["items"]) == 2
        assert body["total"] >= 3
        assert body["limit"] == 2
        assert body["offset"] == 0


class TestDocumentCrud:
    async def test_upload_returns_metadata(self, app_client, auth_headers):
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("notes.txt", io.BytesIO(b"synthetic body"), "text/plain")},
        )
        assert response.status_code == 201
        doc = response.json()["document"]
        assert doc["original_filename"] == "notes.txt"
        assert doc["mime_type"] == "text/plain"
        assert doc["file_size"] == len(b"synthetic body")
        assert len(doc["content_hash"]) == 64
        assert doc["processing_status"] == "pending"

    async def test_storage_key_is_not_exposed(self, app_client, auth_headers):
        """An internal filesystem locator must not reach the client."""
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("x.txt", io.BytesIO(b"data"), "text/plain")},
        )
        assert "storage_key" not in response.json()["document"]

    async def test_upload_with_valid_source(self, app_client, auth_headers):
        source = await app_client.post(
            "/api/v1/sources",
            headers=auth_headers(USER),
            json={"title": "Linked", "source_type": "other"},
        )
        source_id = source.json()["id"]

        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("linked.txt", io.BytesIO(b"body"), "text/plain")},
            data={"source_id": source_id},
        )
        assert response.status_code == 201
        assert response.json()["document"]["source_id"] == source_id

    async def test_upload_with_unknown_source_returns_404(self, app_client, auth_headers):
        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("x.txt", io.BytesIO(b"body"), "text/plain")},
            data={"source_id": str(uuid.uuid4())},
        )
        assert response.status_code == 404

    async def test_list_and_filter_by_status(self, app_client, auth_headers):
        await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("a.txt", io.BytesIO(b"a"), "text/plain")},
        )
        response = await app_client.get(
            "/api/v1/documents?processing_status=pending", headers=auth_headers(USER)
        )
        assert response.status_code == 200
        assert all(d["processing_status"] == "pending" for d in response.json()["items"])

    async def test_delete_reports_exact_counts(self, app_client, auth_headers):
        """SEC-14: counts come from the database, never an optimistic guess.

        Phase 2 note: the inline queue processes the upload before this returns,
        so there genuinely *are* chunks to delete. The assertion is therefore
        against what `/status` reports rather than a hardcoded number — the
        property under test is that the two agree exactly, not that the count
        happens to be one.
        """
        upload = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(USER),
            files={"file": ("del.txt", io.BytesIO(b"body"), "text/plain")},
        )
        doc_id = upload.json()["document"]["id"]

        status_body = (
            await app_client.get(f"/api/v1/documents/{doc_id}/status", headers=auth_headers(USER))
        ).json()
        expected_chunks = status_body["chunk_count"]
        assert expected_chunks > 0, "inline processing should have produced chunks"

        response = await app_client.delete(
            f"/api/v1/documents/{doc_id}", headers=auth_headers(USER)
        )
        assert response.status_code == 200
        body = response.json()
        assert body["deleted"] is True
        assert body["chunks_deleted"] == expected_chunks
        # One vector per chunk, under one model.
        assert body["embeddings_deleted"] == expected_chunks
        assert body["storage_object_removed"] is True

    async def test_delete_unknown_document_returns_404(self, app_client, auth_headers):
        response = await app_client.delete(
            f"/api/v1/documents/{uuid.uuid4()}", headers=auth_headers(USER)
        )
        assert response.status_code == 404

    async def test_no_bulk_delete_endpoint_exists(self, app_client, auth_headers):
        """SEC-05: Cook_GPT's /delete wiped a whole collection by default."""
        response = await app_client.delete("/api/v1/documents", headers=auth_headers(USER))
        assert response.status_code in (404, 405)


class TestErrorEnvelope:
    async def test_errors_use_the_standard_envelope(self, app_client, auth_headers):
        response = await app_client.get(
            f"/api/v1/sources/{uuid.uuid4()}", headers=auth_headers(USER)
        )
        error = response.json()["error"]
        assert set(error) >= {"code", "message", "correlation_id"}

    async def test_validation_errors_do_not_echo_input(self, app_client, auth_headers):
        """Pydantic's default payload includes the offending value; ours must not."""
        secret = "ABCDE1234F-secret-value"
        response = await app_client.post(
            "/api/v1/sources",
            headers=auth_headers(USER),
            json={"title": secret, "source_type": "not_a_valid_type"},
        )
        assert response.status_code == 422
        assert secret not in response.text

    async def test_404_message_is_identical_for_absent_and_foreign(self, app_client, auth_headers):
        a = await app_client.get(
            f"/api/v1/documents/{uuid.uuid4()}", headers=auth_headers("user_one")
        )
        b = await app_client.get(
            f"/api/v1/documents/{uuid.uuid4()}", headers=auth_headers("user_two")
        )
        assert a.json()["error"]["message"] == b.json()["error"]["message"]
