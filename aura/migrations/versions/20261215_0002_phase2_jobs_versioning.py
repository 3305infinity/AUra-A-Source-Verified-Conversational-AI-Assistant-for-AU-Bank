"""Phase 2: background jobs, source versioning, crawl history, chunk provenance.

Revision ID: 0002_phase2
Revises: 0001_initial
Create Date: 2026-12-15

Written by hand, like 0001, because the ordering constraints are not something
autogenerate reasons about:

* `uq_sources_id_owner` must exist before any composite FK targets it.
* `documents.source_version_id` references a table created later in this same
  migration, so the FK is added after both tables exist.
* `chunks.content_hash` is NOT NULL in the model but the table may already hold
  rows. It is added nullable, backfilled with PostgreSQL's own `sha256()`, and
  only then constrained — an ALTER that simply demanded NOT NULL would fail on
  any non-empty deployment.

The partial unique index `uq_source_versions_one_active` is the mechanism that
makes "a failed crawl cannot replace the last good version" a database
guarantee rather than a convention.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_phase2"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()

    # ---------------------------------------------------------------- #
    # Enum types
    # ---------------------------------------------------------------- #
    job_type = postgresql.ENUM(
        "DOCUMENT_INGEST", "SOURCE_CRAWL", name="job_type", create_type=False
    )
    job_status = postgresql.ENUM(
        "PENDING",
        "QUEUED",
        "QUEUE_FAILED",
        "PROCESSING",
        "RETRY_SCHEDULED",
        "COMPLETED",
        "FAILED",
        "CANCELLED",
        name="job_status",
        create_type=False,
    )
    version_status = postgresql.ENUM(
        "PENDING", "ACTIVE", "SUPERSEDED", "FAILED", name="version_status", create_type=False
    )
    crawl_status = postgresql.ENUM(
        "SUCCESS_UNCHANGED",
        "SUCCESS_CHANGED",
        "FAILED",
        "SKIPPED_NOT_APPROVED",
        "SKIPPED_RATE_LIMITED",
        "SKIPPED_ROBOTS",
        name="crawl_status",
        create_type=False,
    )
    for enum_type in (job_type, job_status, version_status, crawl_status):
        enum_type.create(bind, checkfirst=True)

    # ---------------------------------------------------------------- #
    # sources — crawl registry columns
    # ---------------------------------------------------------------- #
    op.add_column("sources", sa.Column("domain", sa.String(length=255), nullable=True))
    op.add_column(
        "sources",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "sources",
        sa.Column("crawl_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "sources",
        sa.Column(
            "crawl_frequency_hours", sa.Integer(), nullable=False, server_default=sa.text("24")
        ),
    )
    op.add_column(
        "sources", sa.Column("last_crawled_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "sources",
        sa.Column("last_successful_crawl_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "sources", sa.Column("current_content_hash", sa.String(length=64), nullable=True)
    )
    op.add_column("sources", sa.Column("current_version_number", sa.Integer(), nullable=True))

    # Server defaults were only needed to populate existing rows. Dropping them
    # keeps the application the single place that decides a default, so the two
    # cannot drift.
    op.alter_column("sources", "is_active", server_default=None)
    op.alter_column("sources", "crawl_enabled", server_default=None)
    op.alter_column("sources", "crawl_frequency_hours", server_default=None)

    op.create_unique_constraint("uq_sources_id_owner", "sources", ["id", "owner_id"])
    op.create_check_constraint(
        "ck_sources_crawl_frequency_positive", "sources", "crawl_frequency_hours >= 1"
    )
    op.create_check_constraint(
        "ck_sources_current_hash_sha256",
        "sources",
        "current_content_hash IS NULL OR length(current_content_hash) = 64",
    )
    op.create_index("ix_sources_domain", "sources", ["domain"])
    op.create_index(
        "ix_sources_crawl_due", "sources", ["crawl_enabled", "is_active", "last_crawled_at"]
    )

    # ---------------------------------------------------------------- #
    # chunks — provenance columns
    # ---------------------------------------------------------------- #
    op.add_column("chunks", sa.Column("content_hash", sa.String(length=64), nullable=True))
    op.add_column("chunks", sa.Column("extraction_method", sa.String(length=32), nullable=True))
    op.add_column("chunks", sa.Column("language", sa.String(length=16), nullable=True))

    # Backfill in the database. Note this hashes the *stored* text, whereas the
    # application hashes a whitespace-normalised form; existing rows therefore
    # get a valid, unique hash that simply will not match a freshly computed
    # one. That is correct and intentional: it means pre-Phase-2 chunks are
    # never falsely treated as "unchanged" and reused.
    op.execute(
        "UPDATE chunks SET content_hash = encode(sha256(content::bytea), 'hex') "
        "WHERE content_hash IS NULL"
    )
    op.alter_column("chunks", "content_hash", nullable=False)
    op.create_check_constraint("ck_chunks_hash_sha256", "chunks", "length(content_hash) = 64")
    op.create_index("ix_chunks_owner_content_hash", "chunks", ["owner_id", "content_hash"])

    # ---------------------------------------------------------------- #
    # documents — title and version link
    # ---------------------------------------------------------------- #
    op.add_column("documents", sa.Column("title", sa.String(length=512), nullable=True))
    op.add_column(
        "documents",
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("ix_documents_source_version_id", "documents", ["source_version_id"])
    op.create_index("ix_documents_owner_hash", "documents", ["owner_id", "content_hash"])

    # ---------------------------------------------------------------- #
    # source_versions
    # ---------------------------------------------------------------- #
    op.create_table(
        "source_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", version_status, nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("fetched_url", sa.String(length=2048), nullable=True),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("content_type", sa.String(length=255), nullable=True),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.ForeignKeyConstraint(
            ["source_id", "owner_id"],
            ["sources.id", "sources.owner_id"],
            name="fk_source_versions_source_owner",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "owner_id", name="uq_source_versions_id_owner"),
        sa.UniqueConstraint(
            "source_id", "version_number", name="uq_source_versions_source_number"
        ),
        sa.CheckConstraint("version_number >= 1", name="ck_source_versions_number_positive"),
        sa.CheckConstraint("length(content_hash) = 64", name="ck_source_versions_hash_sha256"),
    )
    op.create_index("ix_source_versions_owner_id", "source_versions", ["owner_id"])
    op.create_index("ix_source_versions_source_id", "source_versions", ["source_id"])
    op.create_index(
        "ix_source_versions_content_hash", "source_versions", ["source_id", "content_hash"]
    )
    # One ACTIVE version per source, enforced by PostgreSQL. Two concurrent
    # crawls cannot both promote; the loser gets a constraint violation and
    # rolls back, leaving the existing version untouched.
    op.create_index(
        "uq_source_versions_one_active",
        "source_versions",
        ["source_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )

    op.create_foreign_key(
        "fk_documents_source_version",
        "documents",
        "source_versions",
        ["source_version_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # ---------------------------------------------------------------- #
    # crawl_runs
    # ---------------------------------------------------------------- #
    op.create_table(
        "crawl_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", crawl_status, nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("bytes_fetched", sa.BigInteger(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["source_id", "owner_id"],
            ["sources.id", "sources.owner_id"],
            name="fk_crawl_runs_source_owner",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_crawl_runs_owner_id", "crawl_runs", ["owner_id"])
    op.create_index("ix_crawl_runs_source_started", "crawl_runs", ["source_id", "started_at"])

    # ---------------------------------------------------------------- #
    # ingestion_jobs
    # ---------------------------------------------------------------- #
    op.create_table(
        "ingestion_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_type", job_type, nullable=False),
        sa.Column("status", job_status, nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("broker_task_id", sa.String(length=255), nullable=True),
        sa.Column(
            "result",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["document_id", "owner_id"],
            ["documents.id", "documents.owner_id"],
            name="fk_ingestion_jobs_document_owner",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_id", "owner_id"],
            ["sources.id", "sources.owner_id"],
            name="fk_ingestion_jobs_source_owner",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "owner_id", name="uq_ingestion_jobs_id_owner"),
        sa.UniqueConstraint(
            "owner_id", "idempotency_key", name="uq_ingestion_jobs_owner_idempotency"
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_ingestion_jobs_attempts_non_negative"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_ingestion_jobs_max_attempts_positive"),
        # Exactly one target. A row with both or neither would leave the worker
        # guessing what to process.
        sa.CheckConstraint(
            "(document_id IS NOT NULL)::int + (source_id IS NOT NULL)::int = 1",
            name="ck_ingestion_jobs_single_target",
        ),
    )
    op.create_index("ix_ingestion_jobs_owner_id", "ingestion_jobs", ["owner_id"])
    op.create_index("ix_ingestion_jobs_owner_status", "ingestion_jobs", ["owner_id", "status"])
    op.create_index("ix_ingestion_jobs_document_id", "ingestion_jobs", ["document_id"])
    op.create_index("ix_ingestion_jobs_source_id", "ingestion_jobs", ["source_id"])
    op.create_index(
        "ix_ingestion_jobs_status_retry", "ingestion_jobs", ["status", "next_retry_at"]
    )

    # ---------------------------------------------------------------- #
    # processing_errors
    # ---------------------------------------------------------------- #
    op.create_table(
        "processing_errors",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["job_id", "owner_id"],
            ["ingestion_jobs.id", "ingestion_jobs.owner_id"],
            name="fk_processing_errors_job_owner",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("attempt >= 1", name="ck_processing_errors_attempt_positive"),
    )
    op.create_index("ix_processing_errors_owner_id", "processing_errors", ["owner_id"])
    op.create_index("ix_processing_errors_job_id", "processing_errors", ["job_id"])


def downgrade() -> None:
    bind = op.get_bind()

    op.drop_table("processing_errors")
    op.drop_table("ingestion_jobs")
    op.drop_table("crawl_runs")

    op.drop_constraint("fk_documents_source_version", "documents", type_="foreignkey")
    op.drop_table("source_versions")

    op.drop_index("ix_documents_owner_hash", table_name="documents")
    op.drop_index("ix_documents_source_version_id", table_name="documents")
    op.drop_column("documents", "source_version_id")
    op.drop_column("documents", "title")

    op.drop_index("ix_chunks_owner_content_hash", table_name="chunks")
    op.drop_constraint("ck_chunks_hash_sha256", "chunks", type_="check")
    op.drop_column("chunks", "language")
    op.drop_column("chunks", "extraction_method")
    op.drop_column("chunks", "content_hash")

    op.drop_index("ix_sources_crawl_due", table_name="sources")
    op.drop_index("ix_sources_domain", table_name="sources")
    op.drop_constraint("ck_sources_current_hash_sha256", "sources", type_="check")
    op.drop_constraint("ck_sources_crawl_frequency_positive", "sources", type_="check")
    op.drop_constraint("uq_sources_id_owner", "sources", type_="unique")
    for column in (
        "current_version_number",
        "current_content_hash",
        "last_successful_crawl_at",
        "last_crawled_at",
        "crawl_frequency_hours",
        "crawl_enabled",
        "is_active",
        "domain",
    ):
        op.drop_column("sources", column)

    for name in ("crawl_status", "version_status", "job_status", "job_type"):
        postgresql.ENUM(name=name, create_type=False).drop(bind, checkfirst=True)
