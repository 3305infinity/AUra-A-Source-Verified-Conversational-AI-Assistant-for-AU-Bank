"""Cross-tenant isolation tests — Phase 0 SEC-03 and SEC-05.

Cook_GPT let any caller read (`/query`, `/index-info`) or destroy (`/delete`)
any other user's data by naming their ID. These tests use two genuinely
different authenticated identities and assert that neither can see or affect the
other's resources through any endpoint.
"""

from __future__ import annotations

import io

import pytest

from tests.conftest import requires_db

pytestmark = [requires_db]

ALICE = "user_alice_subject"
BOB = "user_bob_subject"


async def _create_source(client, headers, title="Alice's source"):
    response = await client.post(
        "/api/v1/sources",
        headers=headers,
        json={"title": title, "source_type": "other"},
    )
    assert response.status_code == 201
    return response.json()


async def _upload_document(client, headers, name="alice_doc.txt", body=b"alice content"):
    response = await client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": (name, io.BytesIO(body), "text/plain")},
    )
    assert response.status_code == 201, response.text
    return response.json()["document"]


class TestCrossTenantRead:
    async def test_bob_cannot_read_alices_source(self, app_client, auth_headers):
        alice = await _create_source(app_client, auth_headers(ALICE))

        response = await app_client.get(f"/api/v1/sources/{alice['id']}", headers=auth_headers(BOB))
        assert response.status_code == 404

    async def test_bob_cannot_read_alices_document(self, app_client, auth_headers):
        alice_doc = await _upload_document(app_client, auth_headers(ALICE))

        response = await app_client.get(
            f"/api/v1/documents/{alice_doc['id']}", headers=auth_headers(BOB)
        )
        assert response.status_code == 404

    async def test_listing_shows_only_own_sources(self, app_client, auth_headers):
        await _create_source(app_client, auth_headers(ALICE), "Alice only")
        await _create_source(app_client, auth_headers(BOB), "Bob only")

        alice_list = (await app_client.get("/api/v1/sources", headers=auth_headers(ALICE))).json()
        bob_list = (await app_client.get("/api/v1/sources", headers=auth_headers(BOB))).json()

        alice_titles = {item["title"] for item in alice_list["items"]}
        bob_titles = {item["title"] for item in bob_list["items"]}

        assert "Alice only" in alice_titles
        assert "Bob only" not in alice_titles
        assert "Bob only" in bob_titles
        assert "Alice only" not in bob_titles

    async def test_listing_shows_only_own_documents(self, app_client, auth_headers):
        await _upload_document(app_client, auth_headers(ALICE), "alice.txt", b"alice")
        await _upload_document(app_client, auth_headers(BOB), "bob.txt", b"bob")

        alice_list = (await app_client.get("/api/v1/documents", headers=auth_headers(ALICE))).json()
        names = {item["original_filename"] for item in alice_list["items"]}

        assert "alice.txt" in names
        assert "bob.txt" not in names


class TestCrossTenantDelete:
    async def test_bob_cannot_delete_alices_document(self, app_client, auth_headers):
        """SEC-05: unauthenticated/cross-tenant deletion destroyed data in Cook_GPT."""
        alice_doc = await _upload_document(app_client, auth_headers(ALICE))

        attempt = await app_client.delete(
            f"/api/v1/documents/{alice_doc['id']}", headers=auth_headers(BOB)
        )
        assert attempt.status_code == 404

        # Alice's document must still exist and still be readable by Alice.
        check = await app_client.get(
            f"/api/v1/documents/{alice_doc['id']}", headers=auth_headers(ALICE)
        )
        assert check.status_code == 200

    async def test_owner_can_delete_own_document(self, app_client, auth_headers):
        doc = await _upload_document(app_client, auth_headers(ALICE))

        response = await app_client.delete(
            f"/api/v1/documents/{doc['id']}", headers=auth_headers(ALICE)
        )
        assert response.status_code == 200
        body = response.json()
        assert body["deleted"] is True
        assert body["storage_object_removed"] is True

        gone = await app_client.get(f"/api/v1/documents/{doc['id']}", headers=auth_headers(ALICE))
        assert gone.status_code == 404

    async def test_deleting_twice_reports_not_found(self, app_client, auth_headers):
        """No phantom success on a second delete."""
        doc = await _upload_document(app_client, auth_headers(ALICE))
        first = await app_client.delete(
            f"/api/v1/documents/{doc['id']}", headers=auth_headers(ALICE)
        )
        assert first.status_code == 200

        second = await app_client.delete(
            f"/api/v1/documents/{doc['id']}", headers=auth_headers(ALICE)
        )
        assert second.status_code == 404


class TestExistenceDoesNotLeak:
    async def test_other_tenants_resource_is_indistinguishable_from_absent(
        self, app_client, auth_headers
    ):
        """A 403 would confirm the resource exists. Both cases must be 404."""
        import uuid

        alice_doc = await _upload_document(app_client, auth_headers(ALICE))

        existing_other = await app_client.get(
            f"/api/v1/documents/{alice_doc['id']}", headers=auth_headers(BOB)
        )
        nonexistent = await app_client.get(
            f"/api/v1/documents/{uuid.uuid4()}", headers=auth_headers(BOB)
        )

        assert existing_other.status_code == nonexistent.status_code == 404
        assert existing_other.json()["error"]["code"] == nonexistent.json()["error"]["code"]
        assert existing_other.json()["error"]["message"] == nonexistent.json()["error"]["message"]

    async def test_cannot_attach_document_to_another_tenants_source(self, app_client, auth_headers):
        alice_source = await _create_source(app_client, auth_headers(ALICE))

        response = await app_client.post(
            "/api/v1/documents",
            headers=auth_headers(BOB),
            files={"file": ("bob.txt", io.BytesIO(b"bob content"), "text/plain")},
            data={"source_id": alice_source["id"]},
        )
        assert response.status_code == 404


class TestDatabaseLevelIsolation:
    """Isolation is enforced by schema constraints, not only by query predicates."""

    async def test_chunk_owner_must_match_document_owner(self, db_session):
        """The composite FK makes a cross-tenant chunk unrepresentable."""
        import uuid as uuid_module

        from sqlalchemy.exc import IntegrityError

        from app.db.models import Chunk, Document, ProcessingStatus
        from app.repositories.users import UserRepository

        repo = UserRepository(db_session)
        alice = await repo.get_or_create("https://iss.example", "alice_db")
        bob = await repo.get_or_create("https://iss.example", "bob_db")
        await db_session.flush()

        document = Document(
            owner_id=alice.id,
            original_filename="a.txt",
            storage_key=f"{alice.id}/{uuid_module.uuid4()}",
            mime_type="text/plain",
            file_size=10,
            content_hash="a" * 64,
            version=1,
            processing_status=ProcessingStatus.PENDING,
        )
        db_session.add(document)
        await db_session.flush()

        # Bob's owner_id against Alice's document: must violate the composite FK.
        db_session.add(
            Chunk(
                document_id=document.id,
                owner_id=bob.id,
                chunk_index=0,
                content="cross-tenant attempt",
                chunk_metadata={},
            )
        )
        with pytest.raises(IntegrityError):
            await db_session.flush()
