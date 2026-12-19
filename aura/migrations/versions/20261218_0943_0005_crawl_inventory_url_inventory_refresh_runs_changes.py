"""url inventory, refresh runs and change records

Adds the three tables the AU Bank ingestion phase needs on top of the existing
source/version machinery.

`discovered_urls` is deliberately *not* merged into `sources`. A source is
something an administrator approved and AUra may fetch; a discovered URL is
something that merely exists. Keeping them apart is what lets "discovered",
"relevant", "approved", "crawled" and "indexed" stay five distinguishable
numbers instead of one ambiguous count, and it means the inventory can record a
rejected URL — with its reason — without that row ever being mistaken for
permission to fetch it.

`refresh_runs` sits one level above the existing per-source `crawl_runs`:
"did last night's refresh finish?" and "which page failed?" are different
questions. The partial unique index on `status = 'RUNNING'` makes concurrent
refreshes impossible in PostgreSQL rather than in application code.

`content_changes` is append-only history. It points at two `source_versions`
rows rather than copying content, so the evidence for "which version answered
this question?" remains the version history itself.

Revision ID: 0005_crawl_inventory
Revises: 0004_conversations
Create Date: 2026-12-18 09:43:17.880389
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_crawl_inventory"
down_revision: str | None = "0004_conversations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: Created explicitly with checkfirst, matching 0001 and 0004: letting
#: create_table emit the types implicitly makes the migration non-rerunnable
#: after a partial failure, because the type survives the rolled-back table.
_ENUMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("url_inclusion", ("PENDING", "INCLUDED", "EXCLUDED")),
    ("url_content_kind", ("HTML", "PDF", "OTHER", "UNKNOWN")),
    (
        "change_category",
        (
            "NEW_PAGE",
            "REMOVED_PAGE",
            "REDIRECT_CHANGED",
            "RATE_CHANGED",
            "FEE_CHANGED",
            "ELIGIBILITY_CHANGED",
            "EFFECTIVE_DATE_CHANGED",
            "TABLE_CHANGED",
            "EDITORIAL",
        ),
    ),
    ("change_processing_status", ("DETECTED", "INDEXED", "FAILED")),
    ("refresh_trigger", ("SCHEDULED", "MANUAL_FULL", "MANUAL_SELECTED", "MANUAL_RETRY")),
    ("refresh_run_status", ("RUNNING", "SUCCEEDED", "PARTIAL", "FAILED", "INTERRUPTED")),
)


def _enum(name: str) -> postgresql.ENUM:
    """Reference an already-created type without re-emitting CREATE TYPE."""
    labels = next(values for enum_name, values in _ENUMS if enum_name == name)
    return postgresql.ENUM(*labels, name=name, create_type=False)


def upgrade() -> None:
    bind = op.get_bind()
    for name, labels in _ENUMS:
        postgresql.ENUM(*labels, name=name, create_type=False).create(bind, checkfirst=True)

    # ----------------------------------------------------------------- #
    # discovered_urls — the inventory
    # ----------------------------------------------------------------- #
    op.create_table(
        "discovered_urls",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("original_url", sa.String(length=2048), nullable=False),
        sa.Column("final_url", sa.String(length=2048), nullable=True),
        sa.Column("canonical_url", sa.String(length=2048), nullable=False),
        sa.Column("discovery_method", sa.String(length=64), nullable=False),
        sa.Column("discovered_from_url", sa.String(length=2048), nullable=True),
        sa.Column(
            "first_discovered_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_discovered_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("page_category", sa.String(length=64), nullable=True),
        sa.Column("content_kind", _enum("url_content_kind"), nullable=False),
        sa.Column("inclusion", _enum("url_inclusion"), nullable=False),
        sa.Column("inclusion_reason", sa.Text(), nullable=True),
        sa.Column("exclusion_reason", sa.Text(), nullable=True),
        sa.Column("exclusion_class", sa.String(length=64), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("content_type", sa.String(length=255), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("last_crawl_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_successful_crawl_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("failure_count", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=True),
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
        # An exclusion without a reason is the silent discard the phase spec
        # forbids, so the database refuses to store one.
        sa.CheckConstraint(
            "inclusion <> 'EXCLUDED' OR exclusion_reason IS NOT NULL",
            name="ck_discovered_urls_exclusion_has_reason",
        ),
        sa.CheckConstraint(
            "content_hash IS NULL OR length(content_hash) = 64",
            name="ck_discovered_urls_hash_sha256",
        ),
        sa.CheckConstraint("failure_count >= 0", name="ck_discovered_urls_failure_count"),
        sa.CheckConstraint(
            "priority >= 0 AND priority <= 100", name="ck_discovered_urls_priority_range"
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        # SET NULL, not CASCADE: de-registering a source must not erase the
        # knowledge that its URL exists.
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_id", "canonical_url", name="uq_discovered_urls_owner_canonical"),
    )
    op.create_index("ix_discovered_urls_owner_id", "discovered_urls", ["owner_id"], unique=False)
    op.create_index(
        "ix_discovered_urls_owner_inclusion",
        "discovered_urls",
        ["owner_id", "inclusion"],
        unique=False,
    )
    op.create_index(
        "ix_discovered_urls_category",
        "discovered_urls",
        ["owner_id", "page_category"],
        unique=False,
    )
    op.create_index("ix_discovered_urls_source_id", "discovered_urls", ["source_id"], unique=False)
    op.create_index(
        "ix_discovered_urls_crawl_queue",
        "discovered_urls",
        ["owner_id", "inclusion", "priority", "last_crawl_attempt_at"],
        unique=False,
    )

    # ----------------------------------------------------------------- #
    # refresh_runs — one batch crawl
    # ----------------------------------------------------------------- #
    op.create_table(
        "refresh_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("trigger", _enum("refresh_trigger"), nullable=False),
        sa.Column("status", _enum("refresh_run_status"), nullable=False),
        sa.Column("triggered_by", sa.String(length=255), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "heartbeat_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("urls_discovered", sa.Integer(), nullable=False),
        sa.Column("urls_eligible", sa.Integer(), nullable=False),
        sa.Column("urls_crawled", sa.Integer(), nullable=False),
        sa.Column("urls_changed", sa.Integer(), nullable=False),
        sa.Column("urls_unchanged", sa.Integer(), nullable=False),
        sa.Column("urls_failed", sa.Integer(), nullable=False),
        sa.Column("documents_indexed", sa.Integer(), nullable=False),
        sa.Column("pdfs_discovered", sa.Integer(), nullable=False),
        sa.Column("pdfs_indexed", sa.Integer(), nullable=False),
        sa.Column("failure_summary", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name="ck_refresh_runs_finished_after_started",
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_refresh_runs_owner_started", "refresh_runs", ["owner_id", "started_at"], unique=False
    )
    # The concurrency control: at most one RUNNING refresh per tenant, refused
    # by PostgreSQL so two racing workers cannot both win.
    op.create_index(
        "uq_refresh_runs_one_running",
        "refresh_runs",
        ["owner_id"],
        unique=True,
        postgresql_where=sa.text("status = 'RUNNING'"),
    )

    # ----------------------------------------------------------------- #
    # content_changes — append-only change history
    # ----------------------------------------------------------------- #
    op.create_table(
        "content_changes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("refresh_run_id", sa.UUID(), nullable=True),
        sa.Column("previous_version_id", sa.UUID(), nullable=True),
        sa.Column("new_version_id", sa.UUID(), nullable=True),
        sa.Column("category", _enum("change_category"), nullable=False),
        sa.Column("affects_retrieval", sa.Boolean(), nullable=False),
        sa.Column("processing_status", _enum("change_processing_status"), nullable=False),
        sa.Column(
            "detected_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["source_id", "owner_id"],
            ["sources.id", "sources.owner_id"],
            name="fk_content_changes_source_owner",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_content_changes_owner_detected",
        "content_changes",
        ["owner_id", "detected_at"],
        unique=False,
    )
    op.create_index(
        "ix_content_changes_source", "content_changes", ["source_id", "detected_at"], unique=False
    )
    op.create_index(
        "ix_content_changes_category", "content_changes", ["owner_id", "category"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_content_changes_category", table_name="content_changes")
    op.drop_index("ix_content_changes_source", table_name="content_changes")
    op.drop_index("ix_content_changes_owner_detected", table_name="content_changes")
    op.drop_table("content_changes")

    op.drop_index(
        "uq_refresh_runs_one_running",
        table_name="refresh_runs",
        postgresql_where=sa.text("status = 'RUNNING'"),
    )
    op.drop_index("ix_refresh_runs_owner_started", table_name="refresh_runs")
    op.drop_table("refresh_runs")

    op.drop_index("ix_discovered_urls_crawl_queue", table_name="discovered_urls")
    op.drop_index("ix_discovered_urls_source_id", table_name="discovered_urls")
    op.drop_index("ix_discovered_urls_category", table_name="discovered_urls")
    op.drop_index("ix_discovered_urls_owner_inclusion", table_name="discovered_urls")
    op.drop_index("ix_discovered_urls_owner_id", table_name="discovered_urls")
    op.drop_table("discovered_urls")

    # The types outlive their tables unless dropped explicitly, which would
    # make a subsequent upgrade fail on CREATE TYPE.
    for name, _labels in _ENUMS:
        op.execute(f"DROP TYPE IF EXISTS {name}")
