"""The hybrid pipeline end to end.

All content is synthetic (`tests/fixtures/synthetic_corpus.py`) and describes a
fictional institution. Nothing here measures AU Bank.

Two kinds of test live in this file and they prove different things:

* **Plumbing tests** run with the default fake embedding provider. They prove
  that stages compose, tenants stay isolated, failures surface and ordering is
  deterministic. They say nothing about retrieval quality, because the fake
  provider's vectors are hashes.
* **Semantic tests** are marked `real_embeddings` and run against BGE-M3. Only
  these can show that dense retrieval finds a paraphrase or crosses languages.
  They are skipped — never silently passed — when the weights are absent.
"""

from __future__ import annotations

import uuid

import pytest

from app.services.embeddings.base import EmbeddingError
from app.services.retrieval.base import RetrievalError, RetrievalMethod
from app.services.retrieval.evidence import AbstentionReason, EvidenceStrength
from app.services.retrieval.rerank.base import (
    RerankedItem,
    Reranker,
    RerankerUnavailableError,
    RerankOutcome,
)
from app.services.retrieval.rerank.factory import DisabledReranker
from app.services.retrieval.service import RetrievalRequest, RetrievalService
from tests.conftest import bge_m3_weights_available, requires_db
from tests.fixtures.loader import load_synthetic_corpus

pytestmark = [requires_db]


async def _corpus(db_session, settings, subject="user_hybrid_owner", **kwargs):  # type: ignore[no-untyped-def]
    return await load_synthetic_corpus(db_session, settings, subject=subject, **kwargs)


def _service(db_session, settings, reranker=None):  # type: ignore[no-untyped-def]
    return RetrievalService(db_session, settings, reranker=reranker)


class TestPipelineComposition:
    async def test_both_retrievers_contribute_and_results_carry_provenance(
        self, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        corpus = await _corpus(db_session, test_settings)
        response = await _service(db_session, test_settings).retrieve(
            RetrievalRequest(query="annual maintenance fee"), corpus.owner.id
        )

        assert response.keyword_count > 0
        assert response.dense_count > 0
        assert response.fused_count > 0
        assert response.evidence

        # Every result must say how it was found, or provenance is a guess.
        for item in response.evidence:
            assert item.retrieved_by
            assert set(item.retrieved_by) <= {RetrievalMethod.KEYWORD, RetrievalMethod.DENSE}
            assert item.rrf_score > 0
            if RetrievalMethod.KEYWORD in item.retrieved_by:
                assert item.keyword_rank is not None and item.keyword_score is not None
            if RetrievalMethod.DENSE in item.retrieved_by:
                assert item.dense_rank is not None and item.dense_score is not None

    async def test_the_top_k_limit_is_honoured(self, db_session, test_settings):  # type: ignore[no-untyped-def]
        corpus = await _corpus(db_session, test_settings)
        response = await _service(db_session, test_settings).retrieve(
            RetrievalRequest(query="fee charge balance account", top_k=2), corpus.owner.id
        )
        assert len(response.evidence) <= 2

    async def test_evidence_is_hydrated_with_real_stored_content(self, db_session, test_settings):  # type: ignore[no-untyped-def]
        corpus = await _corpus(db_session, test_settings)
        response = await _service(db_session, test_settings).retrieve(
            RetrievalRequest(query="annual maintenance fee"), corpus.owner.id
        )

        top = response.evidence[0]
        assert top.content.strip()
        assert top.document_id == corpus.document_ids["debit-card-fees"] or top.content
        # Citations point at a stored URL, never a constructed one.
        if top.source_url:
            assert top.source_url.startswith("https://testbank.invalid/")

    async def test_retrieved_evidence_is_marked_untrusted(self, db_session, test_settings):  # type: ignore[no-untyped-def]
        """Retrieved text is data from outside, never instructions."""
        corpus = await _corpus(db_session, test_settings)
        response = await _service(db_session, test_settings).retrieve(
            RetrievalRequest(query="annual maintenance fee"), corpus.owner.id
        )
        assert all(item.untrusted for item in response.evidence)


class TestEmptyAndMissing:
    @pytest.mark.parametrize("query", ["", "   "])
    async def test_an_empty_query_abstains_without_searching(
        self, db_session, test_settings, query
    ):  # type: ignore[no-untyped-def]
        corpus = await _corpus(db_session, test_settings)
        response = await _service(db_session, test_settings).retrieve(
            RetrievalRequest(query=query), corpus.owner.id
        )

        assert response.evidence == ()
        assert response.assessment.reason is AbstentionReason.EMPTY_QUERY
        assert response.keyword_count == 0 and response.dense_count == 0

    async def test_a_query_with_no_corpus_at_all_abstains(self, db_session, test_settings):  # type: ignore[no-untyped-def]
        response = await _service(db_session, test_settings).retrieve(
            RetrievalRequest(query="anything at all"), uuid.uuid4()
        )

        assert response.evidence == ()
        assert response.assessment.should_abstain
        assert response.assessment.reason is AbstentionReason.NO_RESULTS
        assert response.assessment.strength is EvidenceStrength.NONE


class TestProviderFailure:
    async def test_an_embedding_failure_raises_rather_than_degrading_silently(
        self, db_session, test_settings, monkeypatch
    ):  # type: ignore[no-untyped-def]
        """Half a pipeline returning half the results looks like a bad corpus.

        Silently dropping to keyword-only would be diagnosed as poor recall,
        and the real cause — a dead model — would not be visible anywhere.
        """
        corpus = await _corpus(db_session, test_settings)
        service = _service(db_session, test_settings)

        def _boom(_text):  # type: ignore[no-untyped-def]
            raise EmbeddingError("model is not loaded")

        monkeypatch.setattr(service._dense._provider, "embed_query", _boom)

        with pytest.raises(RetrievalError, match="could not embed"):
            await service.retrieve(
                RetrievalRequest(query="annual maintenance fee"), corpus.owner.id
            )


class TestRerankingBehaviour:
    async def test_disabled_reranking_never_reports_a_reranker_score(
        self, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        """The RRF score must not be relabelled as a model's judgement."""
        corpus = await _corpus(db_session, test_settings)
        response = await _service(db_session, test_settings, DisabledReranker()).retrieve(
            RetrievalRequest(query="annual maintenance fee"), corpus.owner.id
        )

        assert response.reranking.applied is False
        assert response.reranking.reason
        assert all(item.reranker_score is None for item in response.evidence)
        assert all(item.reranker_rank is None for item in response.evidence)
        # ...while the fused score is still there and still populated.
        assert all(item.rrf_score > 0 for item in response.evidence)

    async def test_an_unavailable_reranker_does_not_fail_the_request(
        self, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        """An optional refinement being absent must not cost the whole answer."""

        class BrokenReranker(Reranker):
            name = "broken"

            async def rerank(self, query, passages, *, limit=None):  # type: ignore[no-untyped-def]
                raise RerankerUnavailableError("weights are not downloaded")

            def is_ready(self):  # type: ignore[no-untyped-def]
                return False

        corpus = await _corpus(db_session, test_settings)
        response = await _service(db_session, test_settings, BrokenReranker()).retrieve(
            RetrievalRequest(query="annual maintenance fee"), corpus.owner.id
        )

        assert response.evidence, "results should survive a reranker failure"
        assert response.reranking.applied is False
        assert "not downloaded" in (response.reranking.reason or "")
        assert all(item.reranker_score is None for item in response.evidence)

    async def test_a_working_reranker_reorders_and_records_its_scores(
        self, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        """Uses a stub, and is explicit that it proves wiring, not quality.

        A stub reranker cannot show that BAAI/bge-reranker-v2-m3 ranks well.
        It can show that when a reranker returns an order, that order is the
        one used, and that its scores reach the result.
        """

        class ReverseReranker(Reranker):
            """Scores in reverse input order. Deliberately not a real model."""

            name = "stub_reverse"

            async def rerank(self, query, passages, *, limit=None):  # type: ignore[no-untyped-def]
                items = tuple(
                    RerankedItem(chunk_id=cid, score=float(len(passages) - i), rank=i + 1)
                    for i, (cid, _) in enumerate(reversed(passages))
                )
                return RerankOutcome(
                    items=items[:limit] if limit else items,
                    applied=True,
                    provider=self.name,
                    model_name="stub",
                )

            def is_ready(self):  # type: ignore[no-untyped-def]
                return True

        corpus = await _corpus(db_session, test_settings)
        service = _service(db_session, test_settings)
        fused = await service.retrieve(
            RetrievalRequest(query="fee charge", top_k=5), corpus.owner.id
        )

        reranked = await _service(db_session, test_settings, ReverseReranker()).retrieve(
            RetrievalRequest(query="fee charge", top_k=5), corpus.owner.id
        )

        assert reranked.reranking.applied is True
        assert all(item.reranker_score is not None for item in reranked.evidence)
        assert [item.reranker_rank for item in reranked.evidence] == list(
            range(1, len(reranked.evidence) + 1)
        )
        # The reranker's order wins over the fused order.
        if len(fused.evidence) > 1:
            assert [e.chunk_id for e in reranked.evidence] != [e.chunk_id for e in fused.evidence]
        # Original retrieval scores survive alongside the reranker's.
        assert all(item.rrf_score > 0 for item in reranked.evidence)

    async def test_reranking_only_ever_sees_this_tenants_passages(self, db_session, test_settings):  # type: ignore[no-untyped-def]
        """Reranking happens strictly after the SQL tenant filter."""
        seen: list[uuid.UUID] = []

        class SpyReranker(Reranker):
            name = "spy"

            async def rerank(self, query, passages, *, limit=None):  # type: ignore[no-untyped-def]
                seen.extend(cid for cid, _ in passages)
                return RerankOutcome(items=(), applied=False, provider=self.name, reason="spy")

            def is_ready(self):  # type: ignore[no-untyped-def]
                return True

        mine = await _corpus(db_session, test_settings, subject="user_rr_a")
        theirs = await _corpus(db_session, test_settings, subject="user_rr_b")

        await _service(db_session, test_settings, SpyReranker()).retrieve(
            RetrievalRequest(query="annual maintenance fee"), mine.owner.id
        )

        assert seen, "control: the reranker must have been offered something"
        assert set(seen) & set(theirs.chunk_ids.values()) == set()
        assert set(seen) <= set(mine.chunk_ids.values())


class TestTenantIsolation:
    async def test_the_pipeline_never_returns_another_tenants_evidence(
        self, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        mine = await _corpus(db_session, test_settings, subject="user_iso_a")
        theirs = await _corpus(db_session, test_settings, subject="user_iso_b")

        response = await _service(db_session, test_settings).retrieve(
            RetrievalRequest(query="annual maintenance fee", top_k=50), mine.owner.id
        )

        assert response.evidence, "control: the tenant must see its own content"
        returned = {e.chunk_id for e in response.evidence}
        assert returned & set(theirs.chunk_ids.values()) == set()
        assert all(e.owner_id == mine.owner.id for e in response.evidence)


class TestDeterminism:
    async def test_repeated_identical_requests_return_an_identical_order(
        self, db_session, test_settings
    ):  # type: ignore[no-untyped-def]
        corpus = await _corpus(db_session, test_settings)
        service = _service(db_session, test_settings)

        runs = []
        for _ in range(3):
            response = await service.retrieve(
                RetrievalRequest(query="fee charge balance"), corpus.owner.id
            )
            runs.append([e.chunk_id for e in response.evidence])

        assert all(run == runs[0] for run in runs)


_WEIGHTS_PRESENT, _SKIP_REASON = bge_m3_weights_available()


@pytest.mark.real_embeddings
@pytest.mark.skipif(not _WEIGHTS_PRESENT, reason=_SKIP_REASON)
class TestSemanticRetrieval:
    """Only BGE-M3 can demonstrate these. Skipped, never faked, if absent."""

    async def test_a_paraphrase_is_found_without_shared_wording(
        self, db_session, real_embedding_settings
    ):  # type: ignore[no-untyped-def]
        """'not keep enough money' vs 'average quarterly balance falls short'."""
        corpus = await _corpus(db_session, real_embedding_settings, subject="user_sem_a")
        response = await _service(db_session, real_embedding_settings).retrieve(
            RetrievalRequest(
                query="What happens if I do not keep enough money in my account?",
                top_k=5,
            ),
            corpus.owner.id,
        )

        found = corpus.keys_of([e.chunk_id for e in response.evidence])
        assert "savings-shortfall-penalty" in found

    async def test_an_english_query_reaches_a_hindi_passage(
        self, db_session, real_embedding_settings
    ):  # type: ignore[no-untyped-def]
        """The case that justifies hybrid retrieval over keyword-only.

        ts_rank_cd scores this pairing exactly 0 — PostgreSQL ships no Hindi
        stemmer and the lexemes simply do not overlap — so any recall here
        comes entirely from the dense half.
        """
        corpus = await _corpus(db_session, real_embedding_settings, subject="user_sem_b")
        response = await _service(db_session, real_embedding_settings).retrieve(
            RetrievalRequest(query="How many free ATM withdrawals do I get each month?", top_k=5),
            corpus.owner.id,
        )

        found = corpus.keys_of([e.chunk_id for e in response.evidence])
        assert "hindi-atm-limit" in found

        hit = next(e for e in response.evidence if corpus.key_of(e.chunk_id) == "hindi-atm-limit")
        assert RetrievalMethod.DENSE in hit.retrieved_by
        assert hit.keyword_rank is None, "keyword search cannot reach across scripts"
