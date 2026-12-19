"""conversations and conversation messages

Adds persistent, tenant-isolated chat history.

Tenancy is structural rather than advisory. `conversations` carries a UNIQUE
`(id, owner_id)` purely so that `conversation_messages` can point at it with a
composite foreign key — the same pattern `chunks` uses against `documents`. A
message whose `owner_id` disagrees with its conversation's is rejected by
PostgreSQL, so cross-tenant insertion fails even if an application predicate
is forgotten.

Revision ID: 0004_conversations
Revises: 0003_retrieval
Create Date: 2026-12-17 23:45:30.903558
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_conversations"
down_revision: str | None = "0003_retrieval"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Created explicitly with checkfirst, matching 0001: letting create_table
    # emit the type implicitly makes the migration non-rerunnable after a
    # partial failure, because the type survives the rolled-back table.
    message_role = postgresql.ENUM(
        "USER",
        "ASSISTANT",
        name="message_role",
        create_type=False,
    )
    message_role.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "conversations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("length(title) <= 200", name="ck_conversations_title_length"),
        sa.CheckConstraint("length(title) > 0", name="ck_conversations_title_not_empty"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "owner_id", name="uq_conversations_id_owner"),
    )
    op.create_index(
        "ix_conversations_owner_active",
        "conversations",
        ["owner_id", "archived_at", "updated_at"],
        unique=False,
    )
    op.create_index("ix_conversations_owner_id", "conversations", ["owner_id"], unique=False)

    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column(
            "role",
            postgresql.ENUM("USER", "ASSISTANT", name="message_role", create_type=False),
            nullable=False,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("client_message_id", sa.String(length=64), nullable=True),
        # clock_timestamp(), not now(): now() is the transaction start time,
        # so a question and its answer written in one transaction would share
        # a timestamp and the transcript order would be undefined.
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(content) <= 8000", name="ck_conversation_messages_content_length"
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "owner_id"],
            ["conversations.id", "conversations.owner_id"],
            name="fk_conversation_messages_conversation_owner",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        # `role` is part of the key because one submission writes two rows,
        # the question and the answer. Without it the constraint rejects the
        # very pair it exists to protect.
        sa.UniqueConstraint(
            "conversation_id",
            "client_message_id",
            "role",
            name="uq_conversation_messages_client_id",
        ),
    )
    op.create_index(
        "ix_conversation_messages_conversation",
        "conversation_messages",
        ["conversation_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_conversation_messages_owner_id",
        "conversation_messages",
        ["owner_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_conversation_messages_owner_id", table_name="conversation_messages")
    op.drop_index("ix_conversation_messages_conversation", table_name="conversation_messages")
    op.drop_table("conversation_messages")
    op.drop_index("ix_conversations_owner_id", table_name="conversations")
    op.drop_index("ix_conversations_owner_active", table_name="conversations")
    op.drop_table("conversations")
    # The type outlives its tables unless dropped explicitly, which would make
    # a subsequent upgrade fail on CREATE TYPE.
    op.execute("DROP TYPE IF EXISTS message_role")
