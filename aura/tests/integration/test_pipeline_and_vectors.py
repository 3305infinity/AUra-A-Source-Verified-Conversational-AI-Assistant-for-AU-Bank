"""End-to-end ingestion and pgvector persistence tests.

These prove acceptance criteria 14 and 15 to the extent Phase 1 honestly can:
1024-dimensional vectors are generated, stored in a `vector(1024)` column, read
back, and compared with a pgvector distance operator.

Vectors come from the deterministic fake provider. The persistence path is
genuinely exercised; the *semantic quality* of embeddings is not, and cannot be
until the real model is installed. That distinction is stated in
docs/provider-decisions.md rather than blurred.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, text

from app.core.config import Environment, Settings
from app.db.models import Chunk, Document, Embedding, ProcessingStatus
from app.repositories.users import UserRepository
from app.services.embeddings.fake import FakeEmbeddingProvider
from app.services.ingestion.pipeline import IngestionPipeline
from app.services.ingestion.registry import build_registry
from app.services.ingestion.transcription.mock import MockTranscriptionProvider
from app.services.storage.local import LocalStorage
from tests.conftest import requires_db

pytestmark = [requires_db, pytest.mark.db]


@pytest.fixture
def pipeline_settings(tmp_path) -> Settings:
    return Settings(
        env=Environment.test,
        storage_root=tmp_path / "storage",
        embedding_provider="fake",
        chunk_size=400,
        chunk_overlap=50,
    )


async def _seed_document(session, storage, owner_id, path, filename, mime="text/plain"):
    """Store a file and create its document row."""

    async def stream():
        yield path.read_bytes()

    stored = await storage.write_stream(stream(), owner_id=owner_id, max_bytes=50_000_000)
    document = Document(
        owner_id=owner_id,
        original_filename=filename,
        storage_key=stored.storage_key,
        mime_type=mime,
        file_size=stored.size_bytes,
        content_hash=stored.sha256,
        version=1,
        processing_status=ProcessingStatus.PENDING,
    )
    session.add(document)
    await session.flush()
    return document


@pytest.fixture
async def seeded(db_session, pipeline_settings):
    """A user, storage and a configured pipeline."""
    user = await UserRepository(db_session).get_or_create(
        "https://test.issuer", "user_pipeline_subject"
    )
    await db_session.flush()

    storage = LocalStorage(pipeline_settings.storage_root)
    pipeline = IngestionPipeline(
        session=db_session,
        storage=storage,
        registry=build_registry(pipeline_settings, transcription=MockTranscriptionProvider()),
        embedder=FakeEmbeddingProvider(),
        settings=pipeline_settings,
    )
    return user, storage, pipeline


class TestTextPipeline:
    async def test_text_document_produces_chunks_and_embeddings(
        self, db_session, seeded, synthetic_text
    ):
        user, storage, pipeline = seeded
        document = await _seed_document(db_session, storage, user.id, synthetic_text, "note.txt")

        outcome = await pipeline.process(document.id, user.id)

        assert outcome.status is ProcessingStatus.COMPLETED
        assert outcome.chunks_created > 0
        assert outcome.embeddings_created == outcome.chunks_created

    async def test_document_status_becomes_completed(self, db_session, seeded, synthetic_text):
        user, storage, pipeline = seeded
        document = await _seed_document(db_session, storage, user.id, synthetic_text, "note.txt")
        await pipeline.process(document.id, user.id)
        await db_session.refresh(document)
        assert document.processing_status is ProcessingStatus.COMPLETED

    async def test_hindi_document_round_trips(self, db_session, seeded, synthetic_hindi_text):
        """Devanagari must survive storage, extraction, chunking and the DB."""
        user, storage, pipeline = seeded
        document = await _seed_document(
            db_session, storage, user.id, synthetic_hindi_text, "hindi.txt"
        )
        outcome = await pipeline.process(document.id, user.id)
        assert outcome.status is ProcessingStatus.COMPLETED

        chunks = (
            (await db_session.execute(select(Chunk).where(Chunk.document_id == document.id)))
            .scalars()
            .all()
        )
        assert any("परीक्षण" in c.content for c in chunks)


class TestVectorPersistence:
    async def test_vectors_are_1024_dimensional_in_the_database(
        self, db_session, seeded, synthetic_text
    ):
        """Acceptance criterion 14 + 15, verified against live PostgreSQL."""
        user, storage, pipeline = seeded
        document = await _seed_document(db_session, storage, user.id, synthetic_text, "note.txt")
        await pipeline.process(document.id, user.id)

        row = (
            await db_session.execute(
                select(Embedding).where(Embedding.owner_id == user.id).limit(1)
            )
        ).scalar_one()

        assert row.dimension == 1024
        assert len(row.vector) == 1024

        # Confirm via PostgreSQL itself, not just the ORM round-trip.
        dim = (
            await db_session.execute(
                text("SELECT vector_dims(vector) FROM embeddings WHERE id = :id"),
                {"id": row.id},
            )
        ).scalar_one()
        assert dim == 1024

    async def test_wrong_dimension_vector_is_rejected_by_postgres(
        self, db_session, seeded, synthetic_text
    ):
        """SEC-13: a mismatched vector cannot be stored.

        pgvector's type adapter rejects it client-side before the statement is
        sent, surfacing as StatementError. The `vector(1024)` column would also
        reject it server-side; the client-side check simply fires first.
        """
        from sqlalchemy.exc import StatementError

        user, storage, pipeline = seeded
        document = await _seed_document(db_session, storage, user.id, synthetic_text, "note.txt")
        await pipeline.process(document.id, user.id)

        chunk = (
            await db_session.execute(select(Chunk).where(Chunk.document_id == document.id).limit(1))
        ).scalar_one()

        db_session.add(
            Embedding(
                chunk_id=chunk.id,
                owner_id=user.id,
                model_name="wrong-dim-model",
                dimension=1024,
                normalized=True,
                vector=[0.1] * 768,  # wrong length on purpose
            )
        )
        with pytest.raises(StatementError):
            await db_session.flush()

    async def test_dimension_check_constraint_rejects_mismatched_metadata(
        self, db_session, seeded, synthetic_text
    ):
        from sqlalchemy.exc import IntegrityError

        user, storage, pipeline = seeded
        document = await _seed_document(db_session, storage, user.id, synthetic_text, "note.txt")
        await pipeline.process(document.id, user.id)

        chunk = (
            await db_session.execute(select(Chunk).where(Chunk.document_id == document.id).limit(1))
        ).scalar_one()

        db_session.add(
            Embedding(
                chunk_id=chunk.id,
                owner_id=user.id,
                model_name="lying-model",
                dimension=768,  # contradicts the 1024 vector
                normalized=True,
                vector=[0.1] * 1024,
            )
        )
        with pytest.raises(IntegrityError):
            await db_session.flush()

    async def test_similarity_search_executes(self, db_session, seeded, synthetic_text):
        """pgvector distance operators work against stored rows."""
        user, storage, pipeline = seeded
        document = await _seed_document(db_session, storage, user.id, synthetic_text, "note.txt")
        await pipeline.process(document.id, user.id)

        probe = FakeEmbeddingProvider().embed_query("synthetic").vectors[0]
        rows = (
            await db_session.execute(
                select(Embedding.id, Embedding.vector.cosine_distance(list(probe)))
                .where(Embedding.owner_id == user.id)
                .order_by(Embedding.vector.cosine_distance(list(probe)))
                .limit(3)
            )
        ).all()

        assert rows
        # Cosine distance is bounded [0, 2].
        assert all(0.0 <= float(distance) <= 2.0 for _, distance in rows)


class TestChunkMetadataPersistence:
    async def test_page_numbers_persist_for_pdf(self, db_session, seeded, synthetic_pdf):
        user, storage, pipeline = seeded
        document = await _seed_document(
            db_session, storage, user.id, synthetic_pdf, "doc.pdf", "application/pdf"
        )
        outcome = await pipeline.process(document.id, user.id)
        assert outcome.status is ProcessingStatus.COMPLETED

        chunks = (
            (await db_session.execute(select(Chunk).where(Chunk.document_id == document.id)))
            .scalars()
            .all()
        )
        assert chunks
        assert all(c.page_number == 1 for c in chunks)

    async def test_csv_section_titles_and_metadata_persist(self, db_session, seeded, synthetic_csv):
        user, storage, pipeline = seeded
        document = await _seed_document(
            db_session, storage, user.id, synthetic_csv, "rates.csv", "text/csv"
        )
        await pipeline.process(document.id, user.id)

        chunk = (
            await db_session.execute(select(Chunk).where(Chunk.document_id == document.id).limit(1))
        ).scalar_one()
        assert chunk.section_title is not None
        assert chunk.chunk_metadata.get("extraction_method") == "csv"

    async def test_audio_timestamps_persist(self, db_session, seeded, synthetic_wav):
        user, storage, pipeline = seeded
        document = await _seed_document(
            db_session, storage, user.id, synthetic_wav, "clip.wav", "audio/wav"
        )
        outcome = await pipeline.process(document.id, user.id)
        assert outcome.status is ProcessingStatus.COMPLETED

        chunks = (
            (
                await db_session.execute(
                    select(Chunk)
                    .where(Chunk.document_id == document.id)
                    .order_by(Chunk.chunk_index)
                )
            )
            .scalars()
            .all()
        )
        assert chunks
        assert chunks[0].start_time_seconds == 0.0
        # Mock output must stay identifiable as fabricated.
        assert chunks[0].chunk_metadata.get("synthetic") is True


class TestStatusAccuracy:
    async def test_disabled_ocr_yields_provider_unavailable_not_failed(
        self, db_session, seeded, synthetic_png
    ):
        """A switched-off capability is not a failure."""
        user, storage, pipeline = seeded
        document = await _seed_document(
            db_session, storage, user.id, synthetic_png, "img.png", "image/png"
        )
        outcome = await pipeline.process(document.id, user.id)

        assert outcome.status is ProcessingStatus.PROVIDER_UNAVAILABLE
        await db_session.refresh(document)
        assert document.processing_status is ProcessingStatus.PROVIDER_UNAVAILABLE
        assert "AURA_OCR_PROVIDER" in (document.processing_error or "")

    async def test_missing_blob_reports_failed(self, db_session, seeded, synthetic_text):
        user, storage, pipeline = seeded
        document = await _seed_document(db_session, storage, user.id, synthetic_text, "gone.txt")
        storage.delete(document.storage_key)

        outcome = await pipeline.process(document.id, user.id)
        assert outcome.status is ProcessingStatus.FAILED
        assert "missing" in (outcome.message or "").lower()

    async def test_pipeline_refuses_another_tenants_document(
        self, db_session, seeded, synthetic_text
    ):
        user, storage, pipeline = seeded
        document = await _seed_document(db_session, storage, user.id, synthetic_text, "note.txt")
        with pytest.raises(ValueError, match="not found"):
            await pipeline.process(document.id, uuid.uuid4())


class TestCascadingDeletion:
    async def test_deleting_document_removes_chunks_and_embeddings(
        self, db_session, seeded, synthetic_text
    ):
        """SEC-14: deletion must be complete and countable."""
        from app.repositories.documents import DocumentRepository

        user, storage, pipeline = seeded
        document = await _seed_document(db_session, storage, user.id, synthetic_text, "note.txt")
        outcome = await pipeline.process(document.id, user.id)
        assert outcome.chunks_created > 0

        result = await DocumentRepository(db_session).delete_for_owner(document.id, user.id)
        assert result.document_deleted is True
        assert result.chunks_deleted == outcome.chunks_created
        assert result.embeddings_deleted == outcome.embeddings_created

        remaining_chunks = (
            await db_session.execute(
                select(func.count(Chunk.id)).where(Chunk.document_id == document.id)
            )
        ).scalar_one()
        assert remaining_chunks == 0
