"""Media through the full ingestion pipeline (Checkpoint E).

Upload → validation → storage → job → transcription → chunking → embedding →
PostgreSQL, for audio and video.

Transcription here is the **mock** provider, so these tests prove the pipeline
wiring — that media reaches the background worker, that timestamps survive into
stored chunks, that a retry does not duplicate rows, and that tenants stay
separated. They prove nothing about speech recognition; that is
`test_whisper_real.py`, and only it may be cited for transcript quality.

The queue is the inline queue (see conftest), which runs the job body in the
same process. The dispatch path itself is covered by `test_celery_dispatch.py`.
"""

from __future__ import annotations

import io
import uuid

import pytest
from sqlalchemy import func, select

from app.core.config import Environment, Settings
from app.db.models import Chunk, Document, Embedding, IngestionJob, JobStatus, ProcessingStatus
from app.services.ingestion.transcription.mock import MockTranscriptionProvider
from tests.conftest import requires_db

pytestmark = [requires_db, pytest.mark.ffmpeg]

USER = "user_media"


@pytest.fixture
def mock_asr_settings(test_settings):
    """Settings with the mock ASR provider enabled."""
    return test_settings.model_copy(update={"asr_provider": "mock"})


@pytest.fixture
async def media_client(app_client_factory, mock_asr_settings):
    async with app_client_factory(settings=mock_asr_settings) as client:
        yield client


async def _upload_media(client, headers, path, name, mime):
    response = await client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": (name, io.BytesIO(path.read_bytes()), mime)},
    )
    return response


async def _chunks_for(session, document_id):
    rows = await session.execute(select(Chunk).where(Chunk.document_id == document_id))
    return list(rows.scalars().all())


class TestAudioEntersThePipeline:
    async def test_an_audio_upload_is_accepted_and_queued(
        self, media_client, auth_headers, media_fixtures
    ):
        """Acceptance criterion 1: audio enters the background pipeline."""
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "briefing.wav", "audio/wav"
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["job_id"]
        assert body["queued"] is True

    async def test_the_request_does_not_carry_the_transcript(
        self, media_client, auth_headers, media_fixtures
    ):
        """Processing must not happen inside the HTTP handler.

        The response describes a queued job; it never contains chunk text,
        which is what it would if the work were done inline in the handler's
        own response path.
        """
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "b.wav", "audio/wav"
        )
        payload = response.json()
        assert "transcript" not in payload
        assert "chunks" not in payload

    async def test_chunks_and_embeddings_are_persisted(
        self, media_client, auth_headers, media_fixtures, db_session
    ):
        """Acceptance criterion 5."""
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["mp3"], "c.mp3", "audio/mpeg"
        )
        document_id = uuid.UUID(response.json()["document"]["id"])

        chunks = await _chunks_for(db_session, document_id)
        assert chunks, "no chunks were stored"

        # Embeddings hang off chunks, not documents, so the count joins.
        embeddings = (
            await db_session.execute(
                select(func.count(Embedding.id))
                .join(Chunk, Chunk.id == Embedding.chunk_id)
                .where(Chunk.document_id == document_id)
            )
        ).scalar_one()
        assert embeddings == len(chunks)

    async def test_the_document_reaches_a_terminal_status(
        self, media_client, auth_headers, media_fixtures, db_session
    ):
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "d.wav", "audio/wav"
        )
        document_id = uuid.UUID(response.json()["document"]["id"])
        document = (
            await db_session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one()
        assert document.processing_status is ProcessingStatus.COMPLETED


class TestVideoEntersThePipeline:
    async def test_a_video_upload_is_transcribed_through_the_pipeline(
        self, media_client, auth_headers, media_fixtures, db_session
    ):
        """Acceptance criterion 2, through the API rather than the extractor."""
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["mp4"], "talk.mp4", "video/mp4"
        )
        assert response.status_code == 201, response.text
        document_id = uuid.UUID(response.json()["document"]["id"])

        chunks = await _chunks_for(db_session, document_id)
        assert chunks

    async def test_an_audio_only_webm_is_accepted(self, media_client, auth_headers, media_fixtures):
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["webm"], "v.webm", "audio/webm"
        )
        assert response.status_code == 201, response.text

    async def test_a_silent_video_completes_with_no_chunks(
        self, media_client, auth_headers, media_fixtures, db_session
    ):
        """Nothing failed; there was simply no speech. That is not an error."""
        response = await _upload_media(
            media_client,
            auth_headers(USER),
            media_fixtures["silent_mp4"],
            "silent.mp4",
            "video/mp4",
        )
        document_id = uuid.UUID(response.json()["document"]["id"])

        document = (
            await db_session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one()
        assert document.processing_status is ProcessingStatus.COMPLETED
        assert await _chunks_for(db_session, document_id) == []


class TestTimestampsArePersisted:
    async def test_stored_chunks_keep_their_timestamps(
        self, media_client, auth_headers, media_fixtures, db_session
    ):
        """Acceptance criterion 4, verified in the database rather than in memory."""
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "t.wav", "audio/wav"
        )
        document_id = uuid.UUID(response.json()["document"]["id"])

        chunks = await _chunks_for(db_session, document_id)
        timed = [c for c in chunks if c.start_time_seconds is not None]
        assert timed, "every timestamp was lost between extraction and storage"
        for chunk in timed:
            assert chunk.end_time_seconds is not None
            assert chunk.end_time_seconds >= chunk.start_time_seconds

    async def test_transcript_provenance_is_stored_on_the_chunk(
        self, media_client, auth_headers, media_fixtures, db_session
    ):
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "p.wav", "audio/wav"
        )
        document_id = uuid.UUID(response.json()["document"]["id"])

        chunks = await _chunks_for(db_session, document_id)
        assert chunks
        meta = chunks[0].chunk_metadata
        assert meta["extraction_method"] == "transcription"
        assert meta["transcription_provider"] == "mock"
        assert meta["document_id"] == str(document_id)
        assert meta["original_filename"] == "p.wav"
        # Mock output must stay identifiable wherever it travels.
        assert meta["synthetic"] is True

    async def test_the_chunk_records_its_own_content_hash(
        self, media_client, auth_headers, media_fixtures, db_session
    ):
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "h.wav", "audio/wav"
        )
        document_id = uuid.UUID(response.json()["document"]["id"])
        chunks = await _chunks_for(db_session, document_id)
        assert chunks
        assert all(len(c.content_hash) == 64 for c in chunks)


class TestRetriesDoNotDuplicate:
    async def test_reprocessing_replaces_rather_than_appends(
        self,
        media_client,
        auth_headers,
        media_fixtures,
        db_session,
        mock_asr_settings,
        db_sessionmaker,
    ):
        """Acceptance criterion 6: a redelivered job must not double the chunks."""
        from app.services.ingestion.jobs.runner import JobRunner

        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "r.wav", "audio/wav"
        )
        body = response.json()
        document_id = uuid.UUID(body["document"]["id"])
        job_id = uuid.UUID(body["job_id"])

        before = await _chunks_for(db_session, document_id)
        assert before

        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        job.status = JobStatus.QUEUED
        await db_session.commit()

        runner = JobRunner(sessionmaker=db_sessionmaker, settings=mock_asr_settings)
        result = await runner.run(job_id, job.owner_id)

        assert result.status is JobStatus.COMPLETED
        after = await _chunks_for(db_session, document_id)
        assert len(after) == len(before)

    async def test_embeddings_are_not_duplicated_on_reprocess(
        self,
        media_client,
        auth_headers,
        media_fixtures,
        db_session,
        mock_asr_settings,
        db_sessionmaker,
    ):
        from app.services.ingestion.jobs.runner import JobRunner

        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "e.wav", "audio/wav"
        )
        body = response.json()
        document_id = uuid.UUID(body["document"]["id"])
        job_id = uuid.UUID(body["job_id"])

        async def count_embeddings() -> int:
            return (
                await db_session.execute(
                    select(func.count(Embedding.id))
                    .join(Chunk, Chunk.id == Embedding.chunk_id)
                    .where(Chunk.document_id == document_id)
                )
            ).scalar_one()

        before = await count_embeddings()
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        job.status = JobStatus.QUEUED
        await db_session.commit()

        await JobRunner(sessionmaker=db_sessionmaker, settings=mock_asr_settings).run(
            job_id, job.owner_id
        )
        assert await count_embeddings() == before


class TestTranscriptionDisabled:
    async def test_audio_is_stored_but_reports_provider_unavailable(
        self, app_client_factory, auth_headers, media_fixtures, db_session, test_settings
    ):
        """Capability off is not failure. The file stays reprocessable.

        This is the Phase 0 conflation the status model exists to prevent: a
        disabled provider and an unreadable file must not look the same.
        """
        async with app_client_factory(
            settings=test_settings.model_copy(update={"asr_provider": "disabled"})
        ) as client:
            response = await _upload_media(
                client, auth_headers(USER), media_fixtures["wav"], "off.wav", "audio/wav"
            )
            assert response.status_code == 201
            document_id = uuid.UUID(response.json()["document"]["id"])

        document = (
            await db_session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one()
        assert document.processing_status is ProcessingStatus.PROVIDER_UNAVAILABLE
        assert document.processing_status is not ProcessingStatus.FAILED
        assert "AURA_ASR_PROVIDER" in (document.processing_error or "")


class TestTenantIsolation:
    async def test_another_tenant_cannot_read_a_media_document(
        self, media_client, auth_headers, media_fixtures
    ):
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "mine.wav", "audio/wav"
        )
        document_id = response.json()["document"]["id"]

        other = await media_client.get(
            f"/api/v1/documents/{document_id}", headers=auth_headers("user_other_media")
        )
        assert other.status_code == 404

    async def test_another_tenant_cannot_read_transcript_status(
        self, media_client, auth_headers, media_fixtures
    ):
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "s.wav", "audio/wav"
        )
        document_id = response.json()["document"]["id"]

        other = await media_client.get(
            f"/api/v1/documents/{document_id}/status",
            headers=auth_headers("user_other_media"),
        )
        assert other.status_code == 404


class TestStoragePathsAreNotExposed:
    async def test_the_upload_response_hides_the_storage_key(
        self, media_client, auth_headers, media_fixtures
    ):
        response = await _upload_media(
            media_client, auth_headers(USER), media_fixtures["wav"], "k.wav", "audio/wav"
        )
        text = response.text
        assert "storage_key" not in text
        assert "var/storage" not in text
        assert "C:\\" not in text

    async def test_a_failure_message_names_no_path(
        self, app_client_factory, auth_headers, media_fixtures, db_session, test_settings
    ):
        async with app_client_factory(
            settings=test_settings.model_copy(update={"asr_provider": "disabled"})
        ) as client:
            response = await _upload_media(
                client, auth_headers(USER), media_fixtures["wav"], "f.wav", "audio/wav"
            )
            document_id = uuid.UUID(response.json()["document"]["id"])

        document = (
            await db_session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one()
        error = document.processing_error or ""
        assert "C:\\" not in error
        assert "/var/" not in error


class TestMockIsRefusedInProduction:
    def test_production_refuses_the_mock_transcriber(self, tmp_path):
        """A fabricated transcript must be impossible to ship."""
        with pytest.raises(Exception) as exc:
            Settings(
                env=Environment.production,
                secret_key="x" * 32,
                storage_root=tmp_path / "s",
                asr_provider="mock",
                job_queue="celery",
                clerk_jwks_url="https://example.com/.well-known/jwks.json",
                clerk_issuer="https://example.com",
            )
        assert "mock" in str(exc.value).lower()

    def test_the_mock_provider_labels_its_output(self):
        provider = MockTranscriptionProvider()
        assert provider.name == "mock"
        assert provider.requires_network is False
