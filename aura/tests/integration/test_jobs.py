"""Background job tests (Phase 2 Step 2).

These exercise the real `JobRunner` against the real test database with the
inline queue. They do **not** prove Celery works — that is a separate concern
covered by `test_celery_dispatch.py`, which skips when Redis is absent rather
than passing quietly.
"""

from __future__ import annotations

import io
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.models import (
    Chunk,
    Document,
    Embedding,
    IngestionJob,
    JobStatus,
    JobType,
    ProcessingError,
    ProcessingStatus,
)
from app.repositories.jobs import IngestionJobRepository, ProcessingErrorRepository
from app.repositories.users import UserRepository
from app.services.ingestion.jobs.base import EnqueueOutcome, JobQueue, QueueHealth
from app.services.ingestion.jobs.runner import (
    JobNotFoundError,
    JobRunner,
    PermanentJobError,
    compute_backoff_seconds,
)
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = [pytest.mark.db, requires_db]

USER = "user_jobs_tester"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


class BrokenQueue(JobQueue):
    """A queue whose broker is always down. Never raises — that is the contract."""

    name = "broken"

    def __init__(self) -> None:
        self.calls = 0

    async def enqueue_document_ingest(self, **_kwargs: object) -> EnqueueOutcome:
        self.calls += 1
        return EnqueueOutcome(dispatched=False, reason="Broker unreachable (simulated).")

    async def enqueue_source_crawl(self, **_kwargs: object) -> EnqueueOutcome:
        self.calls += 1
        return EnqueueOutcome(dispatched=False, reason="Broker unreachable (simulated).")

    async def health(self) -> QueueHealth:
        return QueueHealth(backend=self.name, broker_reachable=False)


async def _upload(client, headers, name: str = "job_doc.txt", body: bytes | None = None):
    payload = body if body is not None else b"AUra synthetic ingestion body. " * 20
    response = await client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": (name, io.BytesIO(payload), "text/plain")},
    )
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# Backoff policy
# --------------------------------------------------------------------------- #


class TestBackoffPolicy:
    def test_backoff_doubles_each_attempt(self, test_settings):
        base = test_settings.job_retry_backoff_seconds
        assert compute_backoff_seconds(1, test_settings) == base
        assert compute_backoff_seconds(2, test_settings) == base * 2
        assert compute_backoff_seconds(3, test_settings) == base * 4

    def test_backoff_is_capped(self, test_settings):
        """Without a cap, a high attempt count schedules a retry hours away."""
        capped = compute_backoff_seconds(40, test_settings)
        assert capped == test_settings.job_retry_backoff_max_seconds

    def test_backoff_does_not_overflow_on_absurd_attempt(self, test_settings):
        """2 ** attempt with an unbounded exponent is a real hazard."""
        assert compute_backoff_seconds(10**6, test_settings) == (
            test_settings.job_retry_backoff_max_seconds
        )


# --------------------------------------------------------------------------- #
# Enqueue and execute
# --------------------------------------------------------------------------- #


class TestUploadEnqueuesAndExecutes:
    async def test_upload_creates_a_job_and_processes_it(self, app_client, auth_headers):
        body = await _upload(app_client, auth_headers(USER))

        assert body["job_id"] is not None
        assert body["queued"] is True
        assert body["queue_detail"] is None
        # The upload response itself always reports the document as pending:
        # it is serialised before processing begins.
        assert body["document"]["processing_status"] == "pending"

        status = await app_client.get(
            f"/api/v1/documents/{body['document']['id']}/status",
            headers=auth_headers(USER),
        )
        assert status.status_code == 200
        detail = status.json()
        assert detail["processing_status"] == "completed"
        assert detail["is_terminal"] is True
        assert detail["chunk_count"] > 0
        assert detail["job"]["status"] == "completed"
        assert detail["job"]["attempts"] == 1

    async def test_job_result_records_real_counts(self, app_client, auth_headers, db_session):
        body = await _upload(app_client, auth_headers(USER), name="counts.txt")
        job_id = uuid.UUID(body["job_id"])

        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()

        chunk_count = len(
            (
                await db_session.execute(
                    select(Chunk).where(Chunk.document_id == uuid.UUID(body["document"]["id"]))
                )
            )
            .scalars()
            .all()
        )
        assert job.result["chunks_created"] == chunk_count
        assert job.result["processing_status"] == "completed"

    async def test_job_type_and_target_are_recorded(self, app_client, auth_headers, db_session):
        body = await _upload(app_client, auth_headers(USER), name="typed.txt")
        job = (
            await db_session.execute(
                select(IngestionJob).where(IngestionJob.id == uuid.UUID(body["job_id"]))
            )
        ).scalar_one()
        assert job.job_type is JobType.DOCUMENT_INGEST
        assert job.document_id == uuid.UUID(body["document"]["id"])
        assert job.source_id is None


# --------------------------------------------------------------------------- #
# Failed queue submission
# --------------------------------------------------------------------------- #


class TestQueueSubmissionFailure:
    async def test_dispatch_failure_is_reported_not_hidden(self, app_client_factory, auth_headers):
        """Step 2: a failed submission must not be reported as success."""
        broken = BrokenQueue()
        async with app_client_factory(job_queue=broken) as client:
            body = await _upload(client, auth_headers(USER), name="broken_queue.txt")

            assert body["queued"] is False
            assert body["job_status"] == "queue_failed"
            # The queue's own reason is surfaced, not replaced by a generic one.
            assert body["queue_detail"] == "Broker unreachable (simulated)."
            assert broken.calls == 1

    async def test_document_survives_a_dispatch_failure(self, app_client_factory, auth_headers):
        """The upload itself still succeeds; only processing has not started."""
        async with app_client_factory(job_queue=BrokenQueue()) as client:
            body = await _upload(client, auth_headers(USER), name="survives.txt")
            document_id = body["document"]["id"]

            fetched = await client.get(
                f"/api/v1/documents/{document_id}", headers=auth_headers(USER)
            )
            assert fetched.status_code == 200
            assert fetched.json()["processing_status"] == "pending"

    async def test_queue_failed_job_is_retryable(self, app_client_factory, auth_headers):
        """QUEUE_FAILED is recoverable, which is why it is not FAILED."""
        async with app_client_factory(job_queue=BrokenQueue()) as client:
            body = await _upload(client, auth_headers(USER), name="recoverable.txt")
            document_id = body["document"]["id"]

            retry = await client.post(
                f"/api/v1/documents/{document_id}/retry", headers=auth_headers(USER)
            )
            # Still broken, so still not queued — but accepted, not rejected.
            assert retry.status_code == 200
            assert retry.json()["queued"] is False
            assert retry.json()["status"] == "queue_failed"


# --------------------------------------------------------------------------- #
# Idempotency
# --------------------------------------------------------------------------- #


class TestIdempotency:
    async def test_one_job_per_document(self, app_client, auth_headers, db_session):
        body = await _upload(app_client, auth_headers(USER), name="idem.txt")
        document_id = uuid.UUID(body["document"]["id"])

        jobs = (
            (
                await db_session.execute(
                    select(IngestionJob).where(IngestionJob.document_id == document_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(jobs) == 1

    async def test_reprocessing_replaces_rather_than_appends(
        self, app_client, auth_headers, db_session, test_settings, db_sessionmaker
    ):
        """A redelivered message must not double the chunks."""
        body = await _upload(app_client, auth_headers(USER), name="redeliver.txt")
        document_id = uuid.UUID(body["document"]["id"])
        job_id = uuid.UUID(body["job_id"])

        before = await _chunk_count(db_session, document_id)
        assert before > 0

        # Re-run the same job, exactly as a broker redelivery would.
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        job.status = JobStatus.QUEUED
        await db_session.commit()

        runner = JobRunner(sessionmaker=db_sessionmaker, settings=test_settings)
        result = await runner.run(job_id, job.owner_id)

        assert result.status is JobStatus.COMPLETED
        assert await _chunk_count(db_session, document_id) == before

    async def test_completed_job_is_not_re_executed(
        self, app_client, auth_headers, db_session, test_settings, db_sessionmaker
    ):
        """A duplicate delivery of a finished job returns the recorded result."""
        body = await _upload(app_client, auth_headers(USER), name="done_once.txt")
        job_id = uuid.UUID(body["job_id"])
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        attempts_before = job.attempts

        runner = JobRunner(sessionmaker=db_sessionmaker, settings=test_settings)
        result = await runner.run(job_id, job.owner_id)
        assert result.status is JobStatus.COMPLETED

        await db_session.refresh(job)
        # No second attempt was consumed.
        assert job.attempts == attempts_before

    async def test_get_or_create_returns_the_same_job(self, app_client, auth_headers, db_session):
        """The same idempotency key must never produce two jobs."""
        body = await _upload(app_client, auth_headers(USER), name="same_key.txt")
        document_id = uuid.UUID(body["document"]["id"])
        job = (
            await db_session.execute(
                select(IngestionJob).where(IngestionJob.document_id == document_id)
            )
        ).scalar_one()

        repo = IngestionJobRepository(db_session)
        again = await repo.get_or_create(
            owner_id=job.owner_id,
            job_type=JobType.DOCUMENT_INGEST,
            idempotency_key=job.idempotency_key,
            document_id=document_id,
        )
        assert again.created is False
        assert again.job.id == job.id

    async def test_a_job_must_have_exactly_one_target(self, db_session):
        """A job with no document and no source would leave the worker guessing."""
        user = await UserRepository(db_session).get_or_create(TEST_ISSUER, "user_no_target")
        repo = IngestionJobRepository(db_session)
        # The database CHECK constraint is the guard, so the failure is a
        # driver-level IntegrityError, not an application exception.
        with pytest.raises(IntegrityError):
            await repo.get_or_create(
                owner_id=user.id,
                job_type=JobType.SOURCE_CRAWL,
                idempotency_key="targetless-key",
            )


# --------------------------------------------------------------------------- #
# Retries
# --------------------------------------------------------------------------- #


class TestRetries:
    async def test_transient_failure_schedules_a_retry(
        self, app_client, auth_headers, db_session, test_settings, db_sessionmaker, monkeypatch
    ):
        body = await _upload(app_client, auth_headers(USER), name="transient.txt")
        job_id = uuid.UUID(body["job_id"])
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        owner_id = job.owner_id

        job.status = JobStatus.QUEUED
        job.attempts = 0
        await db_session.commit()

        runner = JobRunner(sessionmaker=db_sessionmaker, settings=test_settings)

        async def _boom(*_args, **_kwargs):
            raise RuntimeError("simulated transient fault")

        monkeypatch.setattr(runner, "_do_document_ingest", _boom)
        result = await runner.run(job_id, owner_id)

        assert result.status is JobStatus.RETRY_SCHEDULED
        assert result.retry_scheduled is True

        await db_session.refresh(job)
        assert job.status is JobStatus.RETRY_SCHEDULED
        assert job.attempts == 1
        assert job.next_retry_at is not None
        assert "simulated transient fault" in (job.last_error or "")

    async def test_retries_are_bounded(
        self, app_client, auth_headers, db_session, test_settings, db_sessionmaker, monkeypatch
    ):
        """After max_attempts the job is FAILED, not retried forever."""
        body = await _upload(app_client, auth_headers(USER), name="bounded.txt")
        job_id = uuid.UUID(body["job_id"])
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        owner_id = job.owner_id

        job.status = JobStatus.QUEUED
        job.attempts = job.max_attempts - 1
        await db_session.commit()

        runner = JobRunner(sessionmaker=db_sessionmaker, settings=test_settings)

        async def _boom(*_args, **_kwargs):
            raise RuntimeError("still broken")

        monkeypatch.setattr(runner, "_do_document_ingest", _boom)
        result = await runner.run(job_id, owner_id)

        assert result.status is JobStatus.FAILED
        await db_session.refresh(job)
        assert job.attempts == job.max_attempts
        assert job.next_retry_at is None
        assert "gave up after" in (job.last_error or "")

    async def test_permanent_error_skips_retries(
        self, app_client, auth_headers, db_session, test_settings, db_sessionmaker, monkeypatch
    ):
        """Retrying 'no extractor exists' burns capacity and can never succeed."""
        body = await _upload(app_client, auth_headers(USER), name="permanent.txt")
        job_id = uuid.UUID(body["job_id"])
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        owner_id = job.owner_id

        job.status = JobStatus.QUEUED
        job.attempts = 0
        await db_session.commit()

        runner = JobRunner(sessionmaker=db_sessionmaker, settings=test_settings)

        async def _permanent(*_args, **_kwargs):
            raise PermanentJobError("nothing can process this")

        monkeypatch.setattr(runner, "_do_document_ingest", _permanent)
        result = await runner.run(job_id, owner_id)

        assert result.status is JobStatus.FAILED
        await db_session.refresh(job)
        # One attempt consumed, no retry scheduled despite attempts remaining.
        assert job.attempts == 1
        assert job.max_attempts > 1
        assert job.next_retry_at is None

    async def test_failure_history_is_kept_per_attempt(
        self, app_client, auth_headers, db_session, test_settings, db_sessionmaker, monkeypatch
    ):
        """`last_error` is overwritten; the error table keeps the history."""
        body = await _upload(app_client, auth_headers(USER), name="history.txt")
        job_id = uuid.UUID(body["job_id"])
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        owner_id = job.owner_id
        job.status = JobStatus.QUEUED
        job.attempts = 0
        await db_session.commit()

        runner = JobRunner(sessionmaker=db_sessionmaker, settings=test_settings)
        messages = ["first failure", "second failure"]

        for message in messages:

            async def _boom(*_args, _msg=message, **_kwargs):
                raise RuntimeError(_msg)

            monkeypatch.setattr(runner, "_do_document_ingest", _boom)
            await db_session.refresh(job)
            job.status = JobStatus.QUEUED
            await db_session.commit()
            await runner.run(job_id, owner_id)

        errors = await ProcessingErrorRepository(db_session).list_for_job(job_id, owner_id)
        recorded = {error.message for error in errors}
        assert len(errors) == len(messages)
        assert any("first failure" in m for m in recorded)
        assert any("second failure" in m for m in recorded)

    async def test_terminal_failure_marks_the_document_failed(
        self,
        app_client_factory,
        auth_headers,
        db_session,
        test_settings,
        db_sessionmaker,
        monkeypatch,
    ):
        """Otherwise a document sits at `pending` forever with no explanation.

        Uploaded through a broken queue so the document is genuinely unprocessed
        when the runner is invoked.
        """
        async with app_client_factory(job_queue=BrokenQueue()) as client:
            body = await _upload(client, auth_headers(USER), name="doc_failed.txt")

        document_id = uuid.UUID(body["document"]["id"])
        job_id = uuid.UUID(body["job_id"])
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        owner_id = job.owner_id
        job.status = JobStatus.QUEUED
        job.attempts = job.max_attempts - 1
        await db_session.commit()

        runner = JobRunner(sessionmaker=db_sessionmaker, settings=test_settings)

        async def _boom(*_args, **_kwargs):
            raise RuntimeError("fatal")

        monkeypatch.setattr(runner, "_do_document_ingest", _boom)
        await runner.run(job_id, owner_id)

        document = (
            await db_session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one()
        await db_session.refresh(document)
        assert document.processing_status is ProcessingStatus.FAILED

    async def test_a_completed_document_is_never_downgraded(
        self, app_client, auth_headers, db_session, test_settings, db_sessionmaker, monkeypatch
    ):
        """A job's bookkeeping failing must not undo a genuine success."""
        body = await _upload(app_client, auth_headers(USER), name="no_downgrade.txt")
        document_id = uuid.UUID(body["document"]["id"])
        job_id = uuid.UUID(body["job_id"])
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        owner_id = job.owner_id
        job.status = JobStatus.QUEUED
        job.attempts = job.max_attempts - 1
        await db_session.commit()

        runner = JobRunner(sessionmaker=db_sessionmaker, settings=test_settings)

        async def _boom(*_args, **_kwargs):
            raise RuntimeError("bookkeeping blew up")

        monkeypatch.setattr(runner, "_do_document_ingest", _boom)
        await runner.run(job_id, owner_id)

        document = (
            await db_session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one()
        await db_session.refresh(document)
        assert document.processing_status is ProcessingStatus.COMPLETED


# --------------------------------------------------------------------------- #
# Retry endpoint
# --------------------------------------------------------------------------- #


class TestRetryEndpoint:
    async def test_retry_rejects_a_completed_job(self, app_client, auth_headers):
        body = await _upload(app_client, auth_headers(USER), name="already_done.txt")
        response = await app_client.post(
            f"/api/v1/documents/{body['document']['id']}/retry", headers=auth_headers(USER)
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "conflict"

    async def test_retry_of_unknown_document_is_404(self, app_client, auth_headers):
        response = await app_client.post(
            f"/api/v1/documents/{uuid.uuid4()}/retry", headers=auth_headers(USER)
        )
        assert response.status_code == 404

    async def test_retry_does_not_reset_the_attempt_counter(
        self, app_client, auth_headers, db_session
    ):
        """Zeroing attempts would allow unlimited retries of a broken file."""
        body = await _upload(app_client, auth_headers(USER), name="attempts_kept.txt")
        job_id = uuid.UUID(body["job_id"])
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()

        job.status = JobStatus.FAILED
        job.attempts = 1
        await db_session.commit()

        response = await app_client.post(
            f"/api/v1/documents/{body['document']['id']}/retry", headers=auth_headers(USER)
        )
        assert response.status_code == 200

        await db_session.refresh(job)
        assert job.attempts >= 2

    async def test_retry_is_refused_once_attempts_are_exhausted(
        self, app_client, auth_headers, db_session
    ):
        body = await _upload(app_client, auth_headers(USER), name="exhausted.txt")
        job_id = uuid.UUID(body["job_id"])
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        job.status = JobStatus.FAILED
        job.attempts = job.max_attempts
        await db_session.commit()

        response = await app_client.post(
            f"/api/v1/documents/{body['document']['id']}/retry", headers=auth_headers(USER)
        )
        assert response.status_code == 409
        assert "attempts" in response.json()["error"]["message"]


# --------------------------------------------------------------------------- #
# Tenant isolation
# --------------------------------------------------------------------------- #


class TestJobTenantIsolation:
    async def test_status_of_another_tenants_document_is_404(self, app_client, auth_headers):
        body = await _upload(app_client, auth_headers("user_owner_a"), name="private.txt")
        response = await app_client.get(
            f"/api/v1/documents/{body['document']['id']}/status",
            headers=auth_headers("user_intruder_b"),
        )
        # 404, not 403: existence must not leak across tenants.
        assert response.status_code == 404

    async def test_retry_of_another_tenants_document_is_404(self, app_client, auth_headers):
        body = await _upload(app_client, auth_headers("user_owner_c"), name="private2.txt")
        response = await app_client.post(
            f"/api/v1/documents/{body['document']['id']}/retry",
            headers=auth_headers("user_intruder_d"),
        )
        assert response.status_code == 404

    async def test_runner_refuses_a_job_under_the_wrong_owner(
        self, app_client, auth_headers, test_settings, db_sessionmaker
    ):
        """Even with a valid job id, the wrong owner gets nothing."""
        body = await _upload(app_client, auth_headers("user_owner_e"), name="scoped.txt")
        runner = JobRunner(sessionmaker=db_sessionmaker, settings=test_settings)
        with pytest.raises(JobNotFoundError):
            await runner.run(uuid.UUID(body["job_id"]), uuid.uuid4())

    async def test_job_repository_is_owner_scoped(self, db_session):
        user_a = await UserRepository(db_session).get_or_create(TEST_ISSUER, "user_scope_a")
        user_b = await UserRepository(db_session).get_or_create(TEST_ISSUER, "user_scope_b")
        repo = IngestionJobRepository(db_session)
        assert await repo.count_for_owner(user_a.id) == 0
        assert await repo.get_for_owner(uuid.uuid4(), user_b.id) is None


# --------------------------------------------------------------------------- #
# Error-recording safety
# --------------------------------------------------------------------------- #


class TestErrorRecording:
    async def test_recorded_errors_do_not_contain_document_content(
        self, app_client, auth_headers, db_session, test_settings, db_sessionmaker, monkeypatch
    ):
        """SEC-10: an error message must never carry the document text."""
        secret = "SYNTHETIC-SECRET-PHRASE-9731"
        body = await _upload(
            app_client,
            auth_headers(USER),
            name="secret.txt",
            body=f"{secret} ".encode() * 40,
        )
        job_id = uuid.UUID(body["job_id"])
        job = (
            await db_session.execute(select(IngestionJob).where(IngestionJob.id == job_id))
        ).scalar_one()
        owner_id = job.owner_id
        job.status = JobStatus.QUEUED
        await db_session.commit()

        runner = JobRunner(sessionmaker=db_sessionmaker, settings=test_settings)

        async def _boom(*_args, **_kwargs):
            raise RuntimeError("extraction blew up")

        monkeypatch.setattr(runner, "_do_document_ingest", _boom)
        await runner.run(job_id, owner_id)

        errors = (
            (
                await db_session.execute(
                    select(ProcessingError).where(ProcessingError.job_id == job_id)
                )
            )
            .scalars()
            .all()
        )
        assert errors
        for error in errors:
            assert secret not in error.message
        await db_session.refresh(job)
        assert secret not in (job.last_error or "")


async def _chunk_count(session, document_id: uuid.UUID) -> int:
    rows = (
        (await session.execute(select(Chunk).where(Chunk.document_id == document_id)))
        .scalars()
        .all()
    )
    return len(rows)


async def _embedding_count(session, document_id: uuid.UUID) -> int:
    rows = (
        (
            await session.execute(
                select(Embedding)
                .join(Chunk, Chunk.id == Embedding.chunk_id)
                .where(Chunk.document_id == document_id)
            )
        )
        .scalars()
        .all()
    )
    return len(rows)
