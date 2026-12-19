"""0008_widgets — the registry behind the embeddable widget.

A widget id travels in a URL path on a stranger's website, so it is public by
construction. This table is what turns that public string into something
bounded: it names the tenant that owns it, the origins permitted to open a
session with it, and the presentation options the customer may set.

`public_id` is random and unique, never derived from the owner. The length
check is a floor on entropy enforced by the database rather than by whichever
code path happens to create a row — a 4-character id would be guessable, and
the point of the constraint is that no future admin tool can introduce one.

`allowed_origins` and `config` are JSONB rather than separate tables because
both are small, read whole, and never queried by their contents. A widget
lookup is one row by `public_id` on the hot path of every page load that
embeds it.

Revocation is `revoked_at`, not a delete. A revoked widget id may still be
sitting in HTML the tenant no longer controls, and those requests should be
refused by a row that exists rather than fall through to a generic 404 that
tells an operator nothing.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_widgets"
down_revision: str | None = "0007_answer_latency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "widgets",
        # No server default: ids are generated in Python by `_uuid_pk()`, the
        # same as every other table here. A server default would drift from
        # the model and `alembic check` would report it on every run.
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("public_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "allowed_origins",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("public_id", name="uq_widgets_public_id"),
        sa.CheckConstraint("length(public_id) >= 16", name="ck_widgets_public_id_length"),
        sa.CheckConstraint("length(name) > 0", name="ck_widgets_name_not_empty"),
    )
    op.create_index("ix_widgets_owner_id", "widgets", ["owner_id"])


def downgrade() -> None:
    op.drop_index("ix_widgets_owner_id", table_name="widgets")
    op.drop_table("widgets")
