"""The retrieval migration, checked against the live database.

Migration `0003_retrieval` adds three things that retrieval depends on
silently: a generated `search_vector` column, a GIN index over it, and an
HNSW index on the embedding vectors. All three fail *quietly* when absent —
keyword search returns nothing, or a vector query degrades to a sequential
scan that is correct but unusably slow at size. Neither shows up as an error,
which is exactly why they are asserted here.

These tests read `information_schema` and `pg_indexes` rather than inspecting
the migration file. What matters is the state of the database the application
connects to, not what a script intended.
"""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import text

from app.db.models import Chunk, Document, ProcessingStatus
from app.repositories.users import UserRepository
from tests.conftest import requires_db

pytestmark = [requires_db]

#: The tsquery construction `KeywordRetriever` builds, written out in SQL so
#: these tests exercise what the retriever actually sends rather than a
#: convenient approximation of it.
_OR_TSQUERY = (
    "to_tsquery('english', nullif(array_to_string("
    "tsvector_to_array(to_tsvector('english', :q)), ' | '), ''))"
)

# The statements below interpolate `_OR_TSQUERY`, a module constant, and bind
# the query text as `:q`. No user input reaches the SQL string, which is why
# the S608 suppressions are stated once here rather than at each call site.
_MATCH_ONE_SQL = f"SELECT id FROM chunks WHERE search_vector @@ {_OR_TSQUERY} AND id = :cid"  # noqa: S608
_COUNT_ONE_SQL = f"SELECT count(*) FROM chunks WHERE search_vector @@ {_OR_TSQUERY} AND id = :cid"  # noqa: S608
_COUNT_ALL_SQL = f"SELECT count(*) FROM chunks WHERE search_vector @@ {_OR_TSQUERY}"  # noqa: S608
_COUNT_WEBSEARCH_SQL = (
    "SELECT count(*) FROM chunks "
    "WHERE search_vector @@ websearch_to_tsquery('english', :q) AND id = :cid"
)


async def _make_chunk(session, content: str, section_title: str | None = None):  # type: ignore[no-untyped-def]
    owner = await UserRepository(session).get_or_create(
        "https://test.aura.local", f"user_migration_{uuid.uuid4().hex[:8]}"
    )
    document = Document(
        owner_id=owner.id,
        original_filename="migration-fixture.txt",
        title="Migration fixture (synthetic)",
        storage_key=f"synthetic/{uuid.uuid4()}",
        mime_type="text/plain",
        file_size=len(content),
        content_hash=hashlib.sha256(content.encode()).hexdigest(),
        processing_status=ProcessingStatus.COMPLETED,
    )
    session.add(document)
    await session.flush()

    chunk = Chunk(
        document_id=document.id,
        owner_id=owner.id,
        chunk_index=0,
        content=content,
        content_hash=hashlib.sha256(content.encode()).hexdigest(),
        section_title=section_title,
        extraction_method="text",
        chunk_metadata={"synthetic": True},
    )
    session.add(chunk)
    await session.flush()
    return chunk


class TestSchema:
    async def test_the_search_vector_column_exists(self, db_session) -> None:  # type: ignore[no-untyped-def]
        row = (
            await db_session.execute(
                text(
                    "SELECT data_type, is_generated FROM information_schema.columns "
                    "WHERE table_name = 'chunks' AND column_name = 'search_vector'"
                )
            )
        ).first()

        assert row is not None, "migration 0003_retrieval has not been applied"
        assert row.data_type == "tsvector"
        # Generated, not application-maintained. A trigger or an application
        # write would leave the column stale for any row inserted by a path
        # that forgot it — a backfill script, a fixture loader, psql.
        assert row.is_generated == "ALWAYS"

    async def test_the_full_text_index_exists_and_is_gin(self, db_session) -> None:  # type: ignore[no-untyped-def]
        row = (
            await db_session.execute(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE tablename = 'chunks' AND indexname = 'ix_chunks_search_vector'"
                )
            )
        ).first()

        assert row is not None, "the full-text index is missing"
        assert "USING gin" in row.indexdef
        assert "search_vector" in row.indexdef

    async def test_the_tenant_lookup_index_exists(self, db_session) -> None:  # type: ignore[no-untyped-def]
        """Retrieval always filters by owner, so this is on the hot path."""
        row = (
            await db_session.execute(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE tablename = 'chunks' AND indexname = 'ix_chunks_owner_document'"
                )
            )
        ).first()

        assert row is not None
        assert "owner_id" in row.indexdef
        assert "document_id" in row.indexdef

    async def test_the_vector_index_exists_and_uses_cosine(self, db_session) -> None:  # type: ignore[no-untyped-def]
        """The operator class must match the distance the query uses.

        `DenseRetriever` uses `cosine_distance`. An index built for L2 would
        exist, look healthy, and never be used by that query.
        """
        row = (
            await db_session.execute(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE tablename = 'embeddings' AND indexname = 'ix_embeddings_vector_hnsw'"
                )
            )
        ).first()

        assert row is not None, "the vector index is missing"
        assert "USING hnsw" in row.indexdef
        assert "vector_cosine_ops" in row.indexdef


class TestGeneratedColumn:
    async def test_a_new_chunk_is_indexed_without_any_application_write(  # type: ignore[no-untyped-def]
        self, db_session
    ) -> None:
        """Nothing in the ingestion path sets `search_vector`; the database
        does it. If that were not true, every chunk written by a script or a
        fixture would be invisible to keyword search."""
        chunk = await _make_chunk(db_session, "The annual maintenance fee is 199 rupees.")

        vector = (
            await db_session.execute(
                text("SELECT search_vector::text AS tsv FROM chunks WHERE id = :cid"),
                {"cid": chunk.id},
            )
        ).scalar_one()

        assert vector
        assert "annual" in vector
        assert "199" in vector

    async def test_the_vector_updates_when_the_content_changes(self, db_session) -> None:  # type: ignore[no-untyped-def]
        chunk = await _make_chunk(db_session, "Original wording about deposits.")
        chunk.content = "Replacement wording about withdrawals."
        await db_session.flush()

        vector = (
            await db_session.execute(
                text("SELECT search_vector::text AS tsv FROM chunks WHERE id = :cid"),
                {"cid": chunk.id},
            )
        ).scalar_one()

        assert "withdraw" in vector
        assert "deposit" not in vector

    async def test_a_section_title_is_weighted_above_body_text(self, db_session) -> None:  # type: ignore[no-untyped-def]
        """Weight A for the heading, B for the body.

        A heading is a strong statement of what a passage is about, so a match
        there should outrank an incidental mention in prose.
        """
        chunk = await _make_chunk(
            db_session,
            "Some body text mentioning overdraft in passing.",
            section_title="Penalties",
        )

        vector = (
            await db_session.execute(
                text("SELECT search_vector::text AS tsv FROM chunks WHERE id = :cid"),
                {"cid": chunk.id},
            )
        ).scalar_one()

        assert "'penalti':1A" in vector
        assert "B" in vector

    async def test_a_null_section_title_does_not_void_the_vector(self, db_session) -> None:  # type: ignore[no-untyped-def]
        """`coalesce` in the generated expression. Without it, a NULL heading
        would make the whole concatenation NULL and the chunk unsearchable —
        and most chunks have no heading."""
        chunk = await _make_chunk(db_session, "Body text with no heading at all.", None)

        vector = (
            await db_session.execute(
                text("SELECT search_vector::text AS tsv FROM chunks WHERE id = :cid"),
                {"cid": chunk.id},
            )
        ).scalar_one()

        assert vector
        assert "headin" in vector or "head" in vector

    async def test_devanagari_text_is_tokenised_rather_than_dropped(self, db_session) -> None:  # type: ignore[no-untyped-def]
        """The `english` configuration has no Hindi stemmer, so it keeps the
        tokens verbatim. That makes exact Hindi matches work and inflected
        ones miss — which is why the dense half exists, and is documented
        rather than presented as full Hindi support."""
        chunk = await _make_chunk(db_session, "एटीएम से नकद निकासी की सीमा है।")

        vector = (
            await db_session.execute(
                text("SELECT search_vector::text AS tsv FROM chunks WHERE id = :cid"),
                {"cid": chunk.id},
            )
        ).scalar_one()

        assert "एटीएम" in vector


class TestIndexUsability:
    async def test_the_full_text_index_answers_a_match_query(self, db_session) -> None:  # type: ignore[no-untyped-def]
        """End to end through the operator retrieval actually uses."""
        chunk = await _make_chunk(db_session, "Premature withdrawal attracts a penalty.")

        found = (
            await db_session.execute(
                text(_MATCH_ONE_SQL),
                {"q": "premature withdrawal", "cid": chunk.id},
            )
        ).scalar_one_or_none()

        assert found == chunk.id

    async def test_a_question_does_not_require_every_word(self, db_session) -> None:  # type: ignore[no-untyped-def]
        """The reason the retriever ORs lexemes instead of using
        `websearch_to_tsquery`, which ANDs them.

        Users ask whole questions. A conjunction over nine words matches
        almost nothing — measured at Recall@5 0.22 on the synthetic set before
        this changed.
        """
        chunk = await _make_chunk(db_session, "Premature withdrawal attracts a penalty.")
        question = "What is the charge for closing a deposit before its premature withdrawal date?"

        conjunction = (
            await db_session.execute(
                text(_COUNT_WEBSEARCH_SQL),
                {"q": question, "cid": chunk.id},
            )
        ).scalar_one()
        disjunction = (
            await db_session.execute(
                text(_COUNT_ONE_SQL),
                {"q": question, "cid": chunk.id},
            )
        ).scalar_one()

        assert conjunction == 0, "websearch_to_tsquery demands every term"
        assert disjunction == 1, "the OR construction finds the passage"

    async def test_a_malformed_query_does_not_raise(self, db_session) -> None:  # type: ignore[no-untyped-def]
        """`to_tsvector` accepts any text, so operator characters in user
        input are lexemised rather than parsed. `to_tsquery` on the raw string
        would turn `fee & | !` into a 500."""
        for raw in ["fee & | !", '"unclosed quote', "AND OR NOT", "((((", "fee:*:*"]:
            result = await db_session.execute(
                text(_COUNT_ALL_SQL),
                {"q": raw},
            )
            assert result.scalar_one() >= 0

    async def test_a_stopword_only_query_matches_nothing_without_erroring(  # type: ignore[no-untyped-def]
        self, db_session
    ) -> None:
        """`nullif` guards this. `to_tsquery('english', '')` raises."""
        for raw in ["the and of", "   ", "!!!"]:
            result = await db_session.execute(
                text(_COUNT_ALL_SQL),
                {"q": raw},
            )
            assert result.scalar_one() == 0
