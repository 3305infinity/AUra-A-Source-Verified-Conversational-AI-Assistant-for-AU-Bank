"""Ingestion status reporting (Task 3).

The property under test is honesty, not plumbing: `/status` must not describe a
document as indexed when no vector exists for it. "Completed" and "retrievable"
are different claims, and only the second one means a user will ever see the
content in an answer.

These run on the inline queue, so an upload is fully processed by the time the
POST returns.
"""

from __future__ import annotations

import io

from sqlalchemy import delete, select

from app.db.models import Chunk, Embedding
from tests.conftest import requires_db
from tests.integration.test_jobs import BrokenQueue

pytestmark = [requires_db]

USER = "user_status_reader"


async def _upload(client, auth_headers, name="note.txt", body=b"Annual debit card fee is 199."):  # type: ignore[no-untyped-def]
    response = await client.post(
        "/api/v1/documents",
        headers=auth_headers(USER),
        files={"file": (name, io.BytesIO(body), "text/plain")},
    )
    assert response.status_code == 201, response.text
    return response.json()["document"]["id"]


async def _status(client, auth_headers, document_id, subject=USER):  # type: ignore[no-untyped-def]
    response = await client.get(
        f"/api/v1/documents/{document_id}/status", headers=auth_headers(subject)
    )
    assert response.status_code == 200, response.text
    return response.json()


class TestStatusReportsEverythingTask3Requires:
    async def test_all_required_fields_are_present(self, app_client, auth_headers):
        body = await _status(app_client, auth_headers, await _upload(app_client, auth_headers))

        # Identifiers
        assert body["document_id"]
        assert body["document_version"] >= 1
        assert "source_id" in body
        assert "source_version_id" in body

        # Status and failure reason
        assert body["processing_status"] == "completed"
        assert body["processing_error"] is None
        assert body["is_terminal"] is True

        # Counts
        assert body["chunk_count"] > 0
        assert body["embedding_count"] > 0
        assert body["indexed"] is True

        # Timestamps
        assert body["created_at"]
        assert body["updated_at"]

    async def test_attempt_count_and_timestamps_come_from_the_job(self, app_client, auth_headers):
        body = await _status(app_client, auth_headers, await _upload(app_client, auth_headers))
        job = body["job"]
        assert job is not None
        assert job["attempts"] >= 1
        assert job["max_attempts"] >= 1
        assert job["started_at"]
        assert job["finished_at"]
        assert job["last_error"] is None

    async def test_embedding_count_matches_chunk_count_on_a_healthy_document(
        self, app_client, auth_headers
    ):
        """One vector per chunk. A gap between them means a partial index."""
        body = await _status(app_client, auth_headers, await _upload(app_client, auth_headers))
        assert body["embedding_count"] == body["chunk_count"]


class TestIndexedIsNotJustCompleted:
    """The specific thing Task 3 forbids: claiming success without vectors."""

    async def test_vectors_removed_behind_our_back_flips_indexed_to_false(
        self, app_client, auth_headers, db_session
    ):
        """Simulates a half-written index: chunks present, vectors gone.

        The status endpoint must stop claiming the document is retrievable,
        even though `processing_status` still reads `completed` — because the
        pipeline genuinely did complete. Deriving `indexed` from the status
        enum alone would report this as fine.
        """
        document_id = await _upload(app_client, auth_headers)
        before = await _status(app_client, auth_headers, document_id)
        assert before["indexed"] is True

        await db_session.execute(
            delete(Embedding).where(
                # Scoped to this document only.
                Embedding.chunk_id.in_(
                    select(Chunk.id).where(Chunk.document_id == document_id).scalar_subquery()
                )
            )
        )
        await db_session.commit()

        after = await _status(app_client, auth_headers, document_id)
        assert after["processing_status"] == "completed"
        assert after["chunk_count"] > 0
        assert after["embedding_count"] == 0
        assert after["indexed"] is False

    async def test_indexed_is_false_when_dispatch_failed(self, app_client_factory, auth_headers):
        """A document whose dispatch failed has no vectors and is not indexed.

        Reuses the `BrokenQueue` the job tests already define rather than
        declaring a second stub that would drift from the `JobQueue` contract.
        """
        async with app_client_factory(job_queue=BrokenQueue()) as client:
            document_id = await _upload(client, auth_headers)
            body = await _status(client, auth_headers, document_id)
            assert body["indexed"] is False
            assert body["embedding_count"] == 0
            assert body["processing_status"] != "completed"


class TestStatusRespectsTenancy:
    async def test_another_tenant_gets_a_404_not_a_status(self, app_client, auth_headers):
        document_id = await _upload(app_client, auth_headers)
        response = await app_client.get(
            f"/api/v1/documents/{document_id}/status",
            headers=auth_headers("user_someone_else"),
        )
        assert response.status_code == 404

    async def test_status_never_exposes_a_storage_path(self, app_client, auth_headers):
        document_id = await _upload(app_client, auth_headers)
        response = await app_client.get(
            f"/api/v1/documents/{document_id}/status", headers=auth_headers(USER)
        )
        assert "storage_path" not in response.text
        assert "var/storage" not in response.text
        # Broker internals stay internal.
        assert "broker_task_id" not in response.text
        assert "idempotency_key" not in response.text
