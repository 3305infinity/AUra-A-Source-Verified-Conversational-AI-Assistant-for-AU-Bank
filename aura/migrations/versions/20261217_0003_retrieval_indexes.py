"""Phase 3: full-text search vector and vector index for hybrid retrieval.

Revision ID: 0003_retrieval
Revises: 0002_phase2
Create Date: 2026-12-17

Two indexes and one generated column. No new tables: retrieval reads the
chunks and embeddings that ingestion already writes.

**Why a generated column rather than a trigger.** `search_vector` is
`GENERATED ALWAYS AS (...) STORED`, so PostgreSQL recomputes it on every
INSERT and UPDATE of `content` or `section_title`. A trigger would do the same
job but can be dropped, disabled or forgotten in a restore, and the failure is
silent: the index simply stops matching new rows and retrieval quietly loses
recall. A generated column cannot drift from its source, and nothing in the
application has to remember to maintain it. `to_tsvector(regconfig, text)` is
IMMUTABLE when the configuration is a literal, which is what makes this legal.

**Why the weights.** A heading is a stronger signal of aboutness than body
text, so `section_title` is weight A and `content` weight B. `ts_rank_cd` then
ranks a chunk under the heading "Fees and Charges" above one that merely
mentions a fee in passing.

**Why the `english` configuration, given a Hindi-capable product.** Verified
against this PostgreSQL before choosing it:

    to_tsvector('english', 'डेबिट कार्ड का वार्षिक शुल्क 199 रुपये है।')
      -> '199':6 'का':3 'कार्ड':2 'डेबिट':1 'रुपये':7 'वार्षिक':4 ...

Devanagari passes through verbatim — the English stemmer and stopword list do
not touch it — so Hindi content stays matchable by a Hindi query, while English
content still gets stemming ("charges" matching "charge"). What `english`
cannot do is match a Hindi query against English content; that scores exactly
0. PostgreSQL ships no Hindi stemmer, so no configuration would fix it. That
gap is the reason retrieval is hybrid rather than keyword-only: dense BGE-M3
retrieval is cross-lingual and covers it. The configuration is settable via
`AURA_RETRIEVAL_FTS_CONFIG` for deployments whose corpus is a different
language.

**Why HNSW on embeddings.** `embeddings` had no vector index at all — only its
primary key — so every similarity query was a sequential scan over the whole
table. That is tolerable at four rows and not at 200 000. Cosine ops, because
vectors are stored L2-normalised and the provider guarantees it.

Both directions are complete: `downgrade` drops the indexes and the column, and
loses nothing that cannot be regenerated, because the column is derived.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_retrieval"
down_revision: str | None = "0002_phase2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Must match `Settings.retrieval_fts_config`. Baked into the generated column,
#: so changing it is a migration, not a restart — which is correct: the stored
#: tsvectors have to be rebuilt for the change to mean anything.
FTS_CONFIG = "english"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE chunks
        ADD COLUMN search_vector tsvector
        GENERATED ALWAYS AS (
            setweight(to_tsvector('{FTS_CONFIG}'::regconfig, coalesce(section_title, '')), 'A')
            ||
            setweight(to_tsvector('{FTS_CONFIG}'::regconfig, content), 'B')
        ) STORED
        """
    )

    # GIN is the right index for tsvector: it is built for many-keys-per-row
    # containment queries, which is exactly what @@ does.
    op.execute("CREATE INDEX ix_chunks_search_vector ON chunks USING gin (search_vector)")

    # Tenant-first composite. Every retrieval query filters by owner before it
    # ranks, so this is what keeps a large multi-tenant table from scanning
    # another tenant's rows just to discard them.
    op.execute("CREATE INDEX ix_chunks_owner_document ON chunks (owner_id, document_id)")

    op.execute(
        """
        CREATE INDEX ix_embeddings_vector_hnsw
        ON embeddings USING hnsw (vector vector_cosine_ops)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_embeddings_vector_hnsw")
    op.execute("DROP INDEX IF EXISTS ix_chunks_owner_document")
    op.execute("DROP INDEX IF EXISTS ix_chunks_search_vector")
    # The column is derived from `content` and `section_title`, so dropping it
    # destroys no information: re-running `upgrade` reconstructs it exactly.
    op.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS search_vector")
