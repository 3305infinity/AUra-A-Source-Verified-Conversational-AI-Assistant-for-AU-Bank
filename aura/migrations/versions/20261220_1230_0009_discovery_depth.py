"""Record how far a discovered URL sits from a seed.

Recursive link discovery needs a bound on *shape*, not just on volume. The
per-run cap in `crawl_refresh_max_urls` already limits how many URLs one
refresh attempts, but it says nothing about how far from the seed pages those
URLs are, so a single deeply-linked template could walk a crawl away from the
product pages it was pointed at and spend the whole budget there.

`discovery_depth` is 0 for sitemap entries and search hits, which are seeds by
definition, and n+1 for a URL found on a page at depth n. Existing rows all
predate recursive link discovery being wired in, so backfilling them to 0 is
accurate rather than merely convenient: every one of them came from a sitemap.

Revision ID: 0009_discovery_depth
Revises: 0008_widgets
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_discovery_depth"
down_revision = "0008_widgets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "discovered_urls",
        sa.Column(
            "discovery_depth",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.create_check_constraint(
        "ck_discovered_urls_depth_non_negative",
        "discovered_urls",
        "discovery_depth >= 0",
    )
    # Lets the crawl queue prefer shallow URLs without a sort over the whole
    # inventory: product pages sit near the seeds, pagination does not.
    op.create_index(
        "ix_discovered_urls_depth",
        "discovered_urls",
        ["owner_id", "discovery_depth"],
    )


def downgrade() -> None:
    op.drop_index("ix_discovered_urls_depth", table_name="discovered_urls")
    op.drop_constraint(
        "ck_discovered_urls_depth_non_negative",
        "discovered_urls",
        type_="check",
    )
    op.drop_column("discovered_urls", "discovery_depth")
