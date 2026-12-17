"""The retrieval endpoint, over HTTP.

The service-level tests prove the pipeline ranks correctly. This file proves
the *endpoint* is safe to expose: that the tenant comes from the token and
cannot be supplied, that limits are bounded, that nothing internal leaks into
a response body, and that "no evidence" arrives as a well-formed 200 rather
than an error a client would have to guess at.

All content is synthetic. `Testbank` is an invented institution and the
`testbank.invalid` URLs are unreachable by construction — `.invalid` is
reserved by RFC 2606. Nothing here is AU Bank content and no number in it
describes a real product.
"""

from __future__ import annotations

import pytest

from tests.conftest import TEST_ISSUER, requires_db
from tests.fixtures.loader import load_synthetic_corpus

pytestmark = [requires_db]

OWNER = "user_retrieval_api_owner"
OTHER = "user_retrieval_api_other"

SEARCH = "/api/v1/retrieval/search"


@pytest.fixture
async def corpus(db_session, test_settings):  # type: ignore[no-untyped-def]
    """The synthetic corpus, committed so request handlers can see it.

    `issuer` must match the one the test JWT carries. A tenant is the
    `(issuer, subject)` pair, so seeding under a different issuer creates a
    *different* user and every search legitimately returns nothing.
    """
    loaded = await load_synthetic_corpus(
        db_session, test_settings, subject=OWNER, issuer=TEST_ISSUER
    )
    await db_session.commit()
    return loaded


class TestAccess:
    async def test_an_unauthenticated_search_is_refused(self, app_client):  # type: ignore[no-untyped-def]
        response = await app_client.post(SEARCH, json={"query": "annual fee"})
        assert response.status_code == 401

    async def test_a_bearer_token_is_required_not_merely_a_body(self, app_client, corpus):  # type: ignore[no-untyped-def]
        """No query parameter or body field can stand in for a token."""
        response = await app_client.post(
            SEARCH, json={"query": "annual fee"}, headers={"X-Aura-Subject": OWNER}
        )
        assert response.status_code == 401


class TestTenancy:
    async def test_a_client_cannot_ask_on_behalf_of_another_tenant(  # type: ignore[no-untyped-def]
        self, app_client, auth_headers, corpus
    ):
        """`owner_id` in the body is a 422, not a silently ignored field.

        This is the single most important assertion in the file. If
        `extra="forbid"` were ever relaxed, this request would succeed and
        look identical to a legitimate one.
        """
        response = await app_client.post(
            SEARCH,
            json={"query": "annual fee", "owner_id": str(corpus.owner.id)},
            headers=auth_headers(OTHER),
        )
        assert response.status_code == 422

    async def test_another_tenant_sees_none_of_this_corpus(  # type: ignore[no-untyped-def]
        self, app_client, auth_headers, corpus
    ):
        response = await app_client.post(
            SEARCH,
            json={"query": "annual maintenance fee debit card"},
            headers=auth_headers(OTHER),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["evidence"] == []
        assert body["assessment"]["should_abstain"] is True
        assert body["assessment"]["reason"] == "no_results"

    async def test_the_owner_sees_their_own_corpus(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        response = await app_client.post(
            SEARCH,
            json={"query": "annual maintenance fee"},
            headers=auth_headers(OWNER),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["evidence"], "the owner's own corpus should be searchable"
        returned = {item["chunk_id"] for item in body["evidence"]}
        assert returned <= {str(cid) for cid in corpus.chunk_ids.values()}


class TestResponseShape:
    async def test_no_internal_identifiers_leak(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        """`owner_id` and storage keys never appear in a response body."""
        response = await app_client.post(
            SEARCH, json={"query": "annual maintenance fee"}, headers=auth_headers(OWNER)
        )
        raw = response.text
        assert "owner_id" not in raw
        assert "storage_key" not in raw
        assert str(corpus.owner.id) not in raw

    async def test_every_passage_is_marked_untrusted(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        response = await app_client.post(
            SEARCH, json={"query": "annual maintenance fee"}, headers=auth_headers(OWNER)
        )
        evidence = response.json()["evidence"]
        assert evidence
        assert all(item["untrusted"] is True for item in evidence)

    async def test_citations_point_at_stored_urls(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        """A source URL is read from storage, never constructed."""
        response = await app_client.post(
            SEARCH, json={"query": "annual maintenance fee"}, headers=auth_headers(OWNER)
        )
        evidence = response.json()["evidence"]
        assert evidence
        for item in evidence:
            if item["source_url"] is not None:
                assert item["source_url"].startswith("https://testbank.invalid/")

    async def test_each_stage_reports_its_own_score(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        """Keyword, dense and fused scores stay separate and attributable."""
        response = await app_client.post(
            SEARCH, json={"query": "annual maintenance fee"}, headers=auth_headers(OWNER)
        )
        evidence = response.json()["evidence"]
        assert evidence
        for item in evidence:
            assert item["retrieved_by"], "every result names the retriever that found it"
            assert set(item["retrieved_by"]) <= {"keyword", "dense"}
            assert item["rrf_score"] > 0
            if "keyword" in item["retrieved_by"]:
                assert item["keyword_rank"] is not None
            else:
                assert item["keyword_rank"] is None

    async def test_an_unrun_reranker_reports_no_score(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        """Disabled reranking must never dress an RRF score as a model score."""
        response = await app_client.post(
            SEARCH, json={"query": "annual maintenance fee"}, headers=auth_headers(OWNER)
        )
        body = response.json()
        assert body["reranking"]["applied"] is False
        assert body["reranking"]["provider"] == "disabled"
        assert body["reranking"]["reason"]
        assert all(item["reranker_score"] is None for item in body["evidence"])
        assert all(item["reranker_rank"] is None for item in body["evidence"])

    async def test_thresholds_are_declared_uncalibrated(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        response = await app_client.post(
            SEARCH, json={"query": "annual maintenance fee"}, headers=auth_headers(OWNER)
        )
        assert response.json()["assessment"]["thresholds_calibrated"] is False

    async def test_stats_describe_the_pipeline(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        response = await app_client.post(
            SEARCH, json={"query": "annual maintenance fee"}, headers=auth_headers(OWNER)
        )
        stats = response.json()["stats"]
        assert stats["keyword_results"] >= 1
        assert stats["dense_results"] >= 1
        assert stats["fused_results"] >= stats["returned"]
        assert stats["returned"] == len(response.json()["evidence"])


class TestAbstention:
    async def test_nothing_found_is_a_200_not_a_404(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        """An empty corpus match is a result, not a missing endpoint."""
        response = await app_client.post(
            SEARCH,
            json={"query": "zzzqqxv nonexistent terminology"},
            headers=auth_headers(OTHER),
        )
        assert response.status_code == 200
        assert response.json()["assessment"]["reason"] == "no_results"

    async def test_a_whitespace_query_abstains_rather_than_searching(  # type: ignore[no-untyped-def]
        self, app_client, auth_headers, corpus
    ):
        """Passes length validation, is empty after stripping."""
        response = await app_client.post(SEARCH, json={"query": "   "}, headers=auth_headers(OWNER))
        assert response.status_code == 200
        body = response.json()
        assert body["assessment"]["reason"] == "empty_query"
        assert body["assessment"]["should_abstain"] is True
        assert body["evidence"] == []
        assert body["stats"]["keyword_results"] == 0

    async def test_an_abstention_explains_itself(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        response = await app_client.post(
            SEARCH,
            json={"query": "zzzqqxv nonexistent terminology"},
            headers=auth_headers(OTHER),
        )
        assessment = response.json()["assessment"]
        assert assessment["explanation"]
        # Absence of coverage, not a negative answer — stated explicitly so a
        # downstream generator cannot read "no results" as "no, there is none".
        assert "not that the answer is negative" in assessment["explanation"]


class TestRequestValidation:
    async def test_an_empty_query_is_rejected(self, app_client, auth_headers):  # type: ignore[no-untyped-def]
        response = await app_client.post(SEARCH, json={"query": ""}, headers=auth_headers(OWNER))
        assert response.status_code == 422

    async def test_an_oversized_query_is_rejected(self, app_client, auth_headers):  # type: ignore[no-untyped-def]
        """Bounded before it reaches the embedding model, not after."""
        response = await app_client.post(
            SEARCH, json={"query": "a" * 5000}, headers=auth_headers(OWNER)
        )
        assert response.status_code == 422

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("top_k", 0),
            ("top_k", 10_000),
            ("keyword_candidates", 0),
            ("keyword_candidates", 100_000),
            ("dense_candidates", 100_000),
            ("rerank_candidates", 100_000),
            ("rrf_k", 0),
        ],
    )
    async def test_candidate_limits_are_bounded(self, app_client, auth_headers, field, value):  # type: ignore[no-untyped-def]
        """An authenticated user must not be able to ask for unbounded work."""
        response = await app_client.post(
            SEARCH, json={"query": "fees", field: value}, headers=auth_headers(OWNER)
        )
        assert response.status_code == 422

    async def test_a_valid_top_k_is_honoured(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        response = await app_client.post(
            SEARCH,
            json={"query": "fee", "top_k": 2},
            headers=auth_headers(OWNER),
        )
        assert response.status_code == 200
        assert len(response.json()["evidence"]) <= 2

    async def test_an_unknown_field_is_rejected(self, app_client, auth_headers):  # type: ignore[no-untyped-def]
        response = await app_client.post(
            SEARCH,
            json={"query": "fees", "rerank": True},
            headers=auth_headers(OWNER),
        )
        assert response.status_code == 422


class TestDeterminism:
    async def test_the_same_query_returns_the_same_order(self, app_client, auth_headers, corpus):  # type: ignore[no-untyped-def]
        """Two identical requests must not disagree about ranking."""
        payload = {"query": "annual maintenance fee"}
        first = await app_client.post(SEARCH, json=payload, headers=auth_headers(OWNER))
        second = await app_client.post(SEARCH, json=payload, headers=auth_headers(OWNER))
        assert [i["chunk_id"] for i in first.json()["evidence"]] == [
            i["chunk_id"] for i in second.json()["evidence"]
        ]
