"""0007_answer_latency — record how long an answer took.

Latency was not persisted anywhere. It could only be read from logs, which
makes "p95 answer latency" a question nobody could answer from the product,
and Request W asks for latency percentiles on the dashboard.

Nullable, and deliberately so. Every answer stored before this migration has
no measurement, and backfilling one would be inventing data. The analytics
layer therefore reports the **sample size** next to every percentile, so an
operator can see that a p95 computed over four answers is not a service level.

Why a column and not a process-local histogram: a histogram resets on every
restart and is per-worker, so the number shown depends on which process served
the dashboard request. A column gives the same answer to everyone and survives
a deploy.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_answer_latency"
down_revision: str | None = "0006_feedback"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversation_messages",
        sa.Column("latency_ms", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("conversation_messages", "latency_ms")
