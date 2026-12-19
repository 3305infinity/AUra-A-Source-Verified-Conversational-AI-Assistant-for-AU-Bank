"""0006_feedback — answer feedback, plus the indexes analytics needs.

Three things, all in service of Request W.

**`answer_feedback`.** One row per tenant per assistant message, enforced by a
unique constraint rather than by application logic: a retried submission
updates the existing row instead of accumulating beside it. Tenancy is
structural — the composite foreign key to `(conversation_messages.id,
owner_id)` means PostgreSQL rejects feedback pointed at another tenant's
message, so guessing a message id yields a constraint violation rather than a
cross-tenant write.

**`uq_conversation_messages_id_owner`.** The target that composite FK needs.
`conversations` already carried the equivalent for its messages; this extends
the same pattern one level down.

**`ix_conversation_messages_owner_created`.** Analytics groups a tenant's
persisted answers by outcome over a time window. Without this index every
dashboard refresh sequentially scans every message that tenant has ever sent,
which is the "expensive query on every refresh" the request warns against.

Autogenerate produced most of this. Two things were added by hand:

* `DROP TYPE` for the two native enums. `op.drop_table` leaves PostgreSQL enum
  types behind, so a downgrade followed by an upgrade would fail with
  "type feedback_rating already exists".
* `create_type=False` plus explicit creation, so the enum types are created
  once, in a known order, rather than implicitly as a side effect of the
  column definitions.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_feedback"
down_revision: str | None = "0005_crawl_inventory"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_RATING = postgresql.ENUM(
    "HELPFUL",
    "NOT_HELPFUL",
    name="feedback_rating",
    create_type=False,
)

_REASON = postgresql.ENUM(
    "INCORRECT_ANSWER",
    "MISSING_INFORMATION",
    "IRRELEVANT_RESULT",
    "INCORRECT_CITATION",
    "WRONG_LANGUAGE",
    "OTHER",
    name="feedback_reason",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    _RATING.create(bind, checkfirst=True)
    _REASON.create(bind, checkfirst=True)

    # The FK target. Must exist before answer_feedback references it.
    op.create_unique_constraint(
        "uq_conversation_messages_id_owner",
        "conversation_messages",
        ["id", "owner_id"],
    )
    op.create_index(
        "ix_conversation_messages_owner_created",
        "conversation_messages",
        ["owner_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "answer_feedback",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("rating", _RATING, nullable=False),
        sa.Column("reason", _REASON, nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("answer_status", sa.String(length=32), nullable=True),
        sa.Column("answer_intent", sa.String(length=64), nullable=True),
        sa.Column("answer_language", sa.String(length=16), nullable=True),
        sa.Column(
            "cited_source_version_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "length(comment) <= 1000", name="ck_answer_feedback_comment_length"
        ),
        sa.ForeignKeyConstraint(
            ["message_id", "owner_id"],
            ["conversation_messages.id", "conversation_messages.owner_id"],
            name="fk_answer_feedback_message_owner",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "message_id", "owner_id", name="uq_answer_feedback_message_owner"
        ),
    )
    op.create_index(
        "ix_answer_feedback_created", "answer_feedback", ["created_at"], unique=False
    )
    op.create_index(
        "ix_answer_feedback_owner_id", "answer_feedback", ["owner_id"], unique=False
    )
    op.create_index(
        "ix_answer_feedback_rating", "answer_feedback", ["rating", "reason"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_answer_feedback_rating", table_name="answer_feedback")
    op.drop_index("ix_answer_feedback_owner_id", table_name="answer_feedback")
    op.drop_index("ix_answer_feedback_created", table_name="answer_feedback")
    op.drop_table("answer_feedback")

    op.drop_index(
        "ix_conversation_messages_owner_created", table_name="conversation_messages"
    )
    op.drop_constraint(
        "uq_conversation_messages_id_owner", "conversation_messages", type_="unique"
    )

    # Native enum types outlive their table. Without these a downgrade
    # followed by an upgrade fails on "type already exists".
    bind = op.get_bind()
    _REASON.drop(bind, checkfirst=True)
    _RATING.drop(bind, checkfirst=True)
