"""Reciprocal Rank Fusion, checked against values computed by hand.

Every expected number below is written as an explicit arithmetic expression
rather than a decimal literal, so the test states the formula it is checking
instead of a magic constant that could have been copied from a buggy run.
"""

from __future__ import annotations

import uuid

import pytest

from app.services.retrieval.base import Candidate, RetrievalMethod
from app.services.retrieval.fusion import reciprocal_rank_fusion

# Fixed ids, ordered so tie-breaking is predictable and the assertions can
# name a specific winner.
A = uuid.UUID("00000000-0000-0000-0000-0000000000aa")
B = uuid.UUID("00000000-0000-0000-0000-0000000000bb")
C = uuid.UUID("00000000-0000-0000-0000-0000000000cc")
D = uuid.UUID("00000000-0000-0000-0000-0000000000dd")
DOC = uuid.UUID("00000000-0000-0000-0000-00000000d0c0")
OWNER = uuid.UUID("00000000-0000-0000-0000-00000000bee5")


def _candidates(method: RetrievalMethod, *chunk_ids: uuid.UUID) -> list[Candidate]:
    """Build a ranked list; rank is position, score is a stand-in."""
    return [
        Candidate(
            chunk_id=chunk_id,
            document_id=DOC,
            owner_id=OWNER,
            method=method,
            rank=position,
            score=1.0 / position,
        )
        for position, chunk_id in enumerate(chunk_ids, start=1)
    ]


class TestHandCalculatedScores:
    def test_a_single_list_scores_one_over_k_plus_rank(self):
        fused = reciprocal_rank_fusion(_candidates(RetrievalMethod.KEYWORD, A, B), k=60)

        assert fused[0].chunk_id == A
        assert fused[0].rrf_score == pytest.approx(1 / 61)
        assert fused[1].rrf_score == pytest.approx(1 / 62)

    def test_agreement_across_both_lists_sums_the_terms(self):
        """A at rank 1 in both: 1/61 + 1/61."""
        fused = reciprocal_rank_fusion(
            _candidates(RetrievalMethod.KEYWORD, A, B),
            _candidates(RetrievalMethod.DENSE, A, C),
            k=60,
        )
        by_id = {c.chunk_id: c for c in fused}

        assert by_id[A].rrf_score == pytest.approx(1 / 61 + 1 / 61)
        assert by_id[B].rrf_score == pytest.approx(1 / 62)
        assert by_id[C].rrf_score == pytest.approx(1 / 62)
        assert fused[0].chunk_id == A

    def test_agreement_beats_a_single_higher_ranking(self):
        """The property that makes fusion worth doing.

        B is 2nd in both lists: 1/62 + 1/62 = 0.032258...
        A is 1st in one list and absent from the other: 1/61 = 0.016393...

        Two retrievers agreeing that something is nearly best outranks one
        retriever insisting it is best.
        """
        fused = reciprocal_rank_fusion(
            _candidates(RetrievalMethod.KEYWORD, A, B),
            _candidates(RetrievalMethod.DENSE, C, B),
            k=60,
        )

        assert fused[0].chunk_id == B
        assert fused[0].rrf_score == pytest.approx(2 / 62)
        assert fused[0].rrf_score > 1 / 61

    def test_k_changes_how_much_rank_position_matters(self):
        """Small k sharpens the top of the ranking; large k flattens it."""
        lists = (_candidates(RetrievalMethod.KEYWORD, A, B),)

        sharp = reciprocal_rank_fusion(*lists, k=1)
        flat = reciprocal_rank_fusion(*lists, k=1000)

        sharp_gap = sharp[0].rrf_score - sharp[1].rrf_score  # 1/2 - 1/3
        flat_gap = flat[0].rrf_score - flat[1].rrf_score  # 1/1001 - 1/1002

        assert sharp_gap == pytest.approx(1 / 2 - 1 / 3)
        assert flat_gap == pytest.approx(1 / 1001 - 1 / 1002)
        assert sharp_gap > flat_gap

    def test_a_chunk_found_by_only_one_retriever_is_not_penalised(self):
        """It sums one term; it is not multiplied by zero or discarded.

        This is what lets dense retrieval rescue a cross-lingual match that
        keyword search scored exactly 0 on.
        """
        fused = reciprocal_rank_fusion(
            _candidates(RetrievalMethod.KEYWORD),  # found nothing
            _candidates(RetrievalMethod.DENSE, A, B),
            k=60,
        )

        assert [c.chunk_id for c in fused] == [A, B]
        assert fused[0].rrf_score == pytest.approx(1 / 61)
        assert fused[0].keyword_rank is None
        assert fused[0].dense_rank == 1


class TestDeduplication:
    def test_a_chunk_in_both_lists_appears_once(self):
        fused = reciprocal_rank_fusion(
            _candidates(RetrievalMethod.KEYWORD, A, B, C),
            _candidates(RetrievalMethod.DENSE, C, B, A),
            k=60,
        )
        assert len(fused) == 3
        assert len({c.chunk_id for c in fused}) == 3

    def test_both_retrievers_ranks_and_scores_survive(self):
        """Fusion must not destroy the evidence for its own ranking."""
        keyword = _candidates(RetrievalMethod.KEYWORD, A, B)
        dense = _candidates(RetrievalMethod.DENSE, B, A)

        by_id = {c.chunk_id: c for c in reciprocal_rank_fusion(keyword, dense, k=60)}

        assert by_id[A].keyword_rank == 1
        assert by_id[A].dense_rank == 2
        assert by_id[A].keyword_score == pytest.approx(1.0)
        assert by_id[A].dense_score == pytest.approx(0.5)
        assert by_id[A].found_by_both
        assert by_id[A].methods == (RetrievalMethod.KEYWORD, RetrievalMethod.DENSE)

    def test_methods_reports_only_the_retrievers_that_found_it(self):
        fused = reciprocal_rank_fusion(_candidates(RetrievalMethod.DENSE, A), k=60)
        assert fused[0].methods == (RetrievalMethod.DENSE,)
        assert not fused[0].found_by_both


class TestDeterminism:
    def test_exact_ties_resolve_the_same_way_every_time(self):
        """(1,2) and (2,1) score identically by construction.

        This is not a rare edge case — it is what symmetrical disagreement
        between two retrievers always produces — so an unresolved tie would
        make the pipeline irreproducible on common input.
        """
        keyword = _candidates(RetrievalMethod.KEYWORD, A, B)
        dense = _candidates(RetrievalMethod.DENSE, B, A)

        runs = [
            [c.chunk_id for c in reciprocal_rank_fusion(keyword, dense, k=60)] for _ in range(8)
        ]

        assert all(run == runs[0] for run in runs)
        first, second = reciprocal_rank_fusion(keyword, dense, k=60)
        assert first.rrf_score == pytest.approx(second.rrf_score)
        assert first.chunk_id == A, "the lower chunk id must win a tie, deterministically"

    def test_input_order_does_not_change_the_result(self):
        keyword = _candidates(RetrievalMethod.KEYWORD, A, B)
        dense = _candidates(RetrievalMethod.DENSE, C, A)

        forward = reciprocal_rank_fusion(keyword, dense, k=60)
        reverse = reciprocal_rank_fusion(dense, keyword, k=60)

        assert [c.chunk_id for c in forward] == [c.chunk_id for c in reverse]
        assert [c.rrf_score for c in forward] == pytest.approx([c.rrf_score for c in reverse])


class TestBoundaries:
    def test_no_input_produces_no_output(self):
        assert reciprocal_rank_fusion(k=60) == []
        assert reciprocal_rank_fusion([], [], k=60) == []

    def test_the_limit_truncates_after_ranking_not_before(self):
        fused = reciprocal_rank_fusion(
            _candidates(RetrievalMethod.KEYWORD, A, B, C, D),
            _candidates(RetrievalMethod.DENSE, D, C, B, A),
            k=60,
            limit=2,
        )
        assert len(fused) == 2
        full = reciprocal_rank_fusion(
            _candidates(RetrievalMethod.KEYWORD, A, B, C, D),
            _candidates(RetrievalMethod.DENSE, D, C, B, A),
            k=60,
        )
        assert [c.chunk_id for c in fused] == [c.chunk_id for c in full[:2]]

    def test_k_below_one_is_rejected(self):
        with pytest.raises(ValueError, match="at least 1"):
            reciprocal_rank_fusion(_candidates(RetrievalMethod.KEYWORD, A), k=0)

    def test_a_zero_based_rank_is_rejected(self):
        """A 0-based rank would weight the top result 1/k instead of 1/(k+1).

        Silently accepting it would change every fused score by an amount that
        looks like a tuning difference rather than a bug.
        """
        bad = [
            Candidate(
                chunk_id=A,
                document_id=DOC,
                owner_id=OWNER,
                method=RetrievalMethod.KEYWORD,
                rank=0,
                score=1.0,
            )
        ]
        with pytest.raises(ValueError, match="1-based"):
            reciprocal_rank_fusion(bad, k=60)


class TestTenantSafety:
    def test_fusion_preserves_the_owner_on_every_result(self):
        """Fusion does no filtering of its own; it must not lose the owner.

        Tenant isolation is enforced in SQL before anything reaches here. This
        asserts fusion carries the owner through so a later stage can still
        verify it rather than having to trust provenance that was dropped.
        """
        fused = reciprocal_rank_fusion(
            _candidates(RetrievalMethod.KEYWORD, A, B),
            _candidates(RetrievalMethod.DENSE, B, C),
            k=60,
        )
        assert all(c.owner_id == OWNER for c in fused)
