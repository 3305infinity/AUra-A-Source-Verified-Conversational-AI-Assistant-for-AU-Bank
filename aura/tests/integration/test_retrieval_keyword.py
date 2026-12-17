"""PostgreSQL full-text retrieval.

All content here is synthetic (`tests/fixtures/synthetic_corpus.py`) and
describes a fictional institution. Nothing measured in this file says anything
about AU Bank.

These tests use the fake embedding provider, which is fine because keyword
retrieval does not consult embeddings at all. The corpus loader still writes
vectors so the same fixture serves the dense tests.
"""

from __future__ import annotations

import uuid

import pytest

from app.db.models import ApprovalStatus, ProcessingStatus, VersionStatus
from app.services.retrieval.base import RetrievalMethod
from app.services.retrieval.keyword import KeywordRetriever
from tests.conftest import requires_db
from tests.fixtures.loader import load_synthetic_corpus

pytestmark = [requires_db]


@pytest.fixture
def retriever(db_session, test_settings):  # type: ignore[no-untyped-def]
    return KeywordRetriever(db_session, fts_config=test_settings.retrieval_fts_config)


async def _corpus(db_session, test_settings, subject="user_kw_owner", **kwargs):  # type: ignore[no-untyped-def]
    return await load_synthetic_corpus(
        db_session, test_settings, subject=subject, with_embeddings=False, **kwargs
    )


class TestExactMatching:
    async def test_an_exact_phrase_finds_its_passage(self, retriever, db_session, test_settings):  # type: ignore[no-untyped-def]
        corpus = await _corpus(db_session, test_settings)
        results = await retriever.search(
            "annual maintenance fee debit card", corpus.owner.id, limit=10
        )
        assert results, "full-text search returned nothing for an exact-term query"
        assert corpus.key_of(results[0].chunk_id) == "debit-annual-fee"

    async def test_stemming_matches_a_different_word_form(
        self, retriever, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        """'charges' must match 'charge'. This is what the english config buys."""
        corpus = await _corpus(db_session, test_settings)
        results = await retriever.search("replacement charges", corpus.owner.id, limit=10)
        assert "debit-replacement-charge" in corpus.keys_of([r.chunk_id for r in results])

    async def test_results_are_ranked_and_carry_provenance(
        self, retriever, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        corpus = await _corpus(db_session, test_settings)
        results = await retriever.search("savings interest rate", corpus.owner.id, limit=5)

        assert [r.rank for r in results] == list(range(1, len(results) + 1))
        assert all(r.method is RetrievalMethod.KEYWORD for r in results)
        assert all(r.score >= 0 for r in results)
        # Ranks must be strictly descending by score, or RRF downstream is
        # fusing a ranking that does not reflect the scores.
        assert [r.score for r in results] == sorted((r.score for r in results), reverse=True)

    async def test_the_limit_is_respected(self, retriever, db_session, test_settings):  # type: ignore[no-untyped-def]
        corpus = await _corpus(db_session, test_settings)
        results = await retriever.search("fee charge balance account", corpus.owner.id, limit=2)
        assert len(results) <= 2


class TestMalformedAndEmptyQueries:
    """`websearch_to_tsquery` was chosen so none of these can reach the parser."""

    @pytest.mark.parametrize("query", ["", "   ", "\n\t "])
    async def test_an_empty_query_returns_nothing_without_raising(
        self, retriever, db_session, test_settings, query
    ):  # type: ignore[no-untyped-def]
        corpus = await _corpus(db_session, test_settings)
        assert await retriever.search(query, corpus.owner.id, limit=10) == []

    @pytest.mark.parametrize(
        "query",
        [
            "fees & ",  # trailing operator
            "card (annual",  # unbalanced paren
            "!!!",  # operators only
            "a | | b",  # doubled operator
            "'; DROP TABLE chunks; --",
            "fee <-> ",  # trailing phrase operator
            ":*",  # bare prefix match
        ],
    )
    async def test_malformed_input_is_handled_rather_than_raising(
        self, retriever, db_session, test_settings, query
    ):  # type: ignore[no-untyped-def]
        """`to_tsquery` would raise a database error on most of these.

        A 500 from a search box is both a usability failure and a probe an
        attacker can use to map the backend.
        """
        corpus = await _corpus(db_session, test_settings)
        results = await retriever.search(query, corpus.owner.id, limit=10)
        assert isinstance(results, list)

    async def test_the_injection_attempt_did_not_execute(
        self, retriever, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        """Parameterised, so the table is still there afterwards."""
        corpus = await _corpus(db_session, test_settings)
        await retriever.search("'; DROP TABLE chunks; --", corpus.owner.id, limit=10)
        still_there = await retriever.search("annual maintenance fee", corpus.owner.id, limit=5)
        assert still_there

    async def test_an_overlong_query_does_not_raise(self, retriever, db_session, test_settings):  # type: ignore[no-untyped-def]
        corpus = await _corpus(db_session, test_settings)
        results = await retriever.search("fee " * 5000, corpus.owner.id, limit=5)
        assert isinstance(results, list)


class TestVisibilityFiltering:
    """Each test loads the corpus in a state that must make it unretrievable.

    The control case above proves the same query finds content when the state
    is healthy, so a zero here is the filter working rather than a broken
    query.
    """

    async def test_an_incomplete_document_is_not_retrievable(
        self, retriever, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        corpus = await _corpus(
            db_session, test_settings, processing_status=ProcessingStatus.EXTRACTING
        )
        assert await retriever.search("annual maintenance fee", corpus.owner.id, limit=10) == []

    @pytest.mark.parametrize(
        "status", [VersionStatus.SUPERSEDED, VersionStatus.PENDING, VersionStatus.FAILED]
    )
    async def test_a_non_active_version_is_not_retrievable(
        self, retriever, db_session, test_settings, status
    ):  # type: ignore[no-untyped-def]
        """A superseded fee must never be quoted, and a pending one is not yet real."""
        corpus = await _corpus(db_session, test_settings, version_status=status)
        assert await retriever.search("annual maintenance fee", corpus.owner.id, limit=10) == []

    @pytest.mark.parametrize(
        "status", [ApprovalStatus.PENDING, ApprovalStatus.REJECTED, ApprovalStatus.WITHDRAWN]
    )
    async def test_an_unapproved_source_is_not_retrievable(
        self, retriever, db_session, test_settings, status
    ):  # type: ignore[no-untyped-def]
        """Approval is re-checked at read time, so revoking it takes effect at once."""
        corpus = await _corpus(db_session, test_settings, approval_status=status)
        assert await retriever.search("annual maintenance fee", corpus.owner.id, limit=10) == []

    async def test_a_plain_upload_with_no_source_is_still_retrievable(
        self, retriever, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        """The outer joins exist for this case.

        An inner join to sources would make every uploaded document invisible,
        which reads as poor recall rather than as a filter bug.
        """
        from tests.fixtures.synthetic_corpus import DOCUMENTS, SyntheticDocument

        sourceless = tuple(
            SyntheticDocument(key=d.key, title=d.title, chunks=d.chunks, source_url=None)
            for d in DOCUMENTS
        )
        corpus = await _corpus(db_session, test_settings, documents=sourceless)
        results = await retriever.search("annual maintenance fee", corpus.owner.id, limit=10)
        # The claim is visibility, not ranking: assert the passage is reachable,
        # not which of several legitimate matches ts_rank_cd puts first.
        assert "debit-annual-fee" in corpus.keys_of([r.chunk_id for r in results])

    async def test_a_deleted_document_takes_its_chunks_with_it(
        self, retriever, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        from sqlalchemy import delete

        from app.db.models import Document

        corpus = await _corpus(db_session, test_settings)
        assert await retriever.search("annual maintenance fee", corpus.owner.id, limit=10)

        await db_session.execute(
            delete(Document).where(Document.id == corpus.document_ids["debit-card-fees"])
        )
        await db_session.flush()

        results = await retriever.search("annual maintenance fee", corpus.owner.id, limit=10)
        assert "debit-annual-fee" not in corpus.keys_of([r.chunk_id for r in results])


class TestTenantIsolation:
    async def test_one_tenant_never_sees_anothers_chunks(
        self, retriever, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        mine = await _corpus(db_session, test_settings, subject="user_tenant_a")
        theirs = await _corpus(db_session, test_settings, subject="user_tenant_b")
        assert mine.owner.id != theirs.owner.id

        results = await retriever.search("annual maintenance fee", mine.owner.id, limit=50)
        assert results, "control: the query must find something for its own tenant"

        returned = {r.chunk_id for r in results}
        assert returned & set(theirs.chunk_ids.values()) == set()
        assert all(r.owner_id == mine.owner.id for r in results)

    async def test_an_unknown_tenant_gets_nothing(self, retriever, db_session, test_settings):  # type: ignore[no-untyped-def]
        await _corpus(db_session, test_settings)
        assert await retriever.search("annual maintenance fee", uuid.uuid4(), limit=10) == []


class TestDeterminism:
    async def test_identical_queries_return_an_identical_order(
        self, retriever, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        """Ties are broken explicitly, so repeated runs cannot diverge.

        Fusion downstream consumes rank position, so a non-deterministic order
        here would make the whole pipeline irreproducible.
        """
        corpus = await _corpus(db_session, test_settings)
        runs = [
            [r.chunk_id for r in await retriever.search("fee charge", corpus.owner.id, limit=10)]
            for _ in range(4)
        ]
        assert all(run == runs[0] for run in runs)
