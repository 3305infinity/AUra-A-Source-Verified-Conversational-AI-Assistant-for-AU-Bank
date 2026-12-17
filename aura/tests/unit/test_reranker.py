"""Reranking: ordering, and refusing to invent scores.

The reranker weights are a ~2.3 GB optional download that is **not** present
on this machine, so almost everything here tests the surrounding contract
rather than the model: that a disabled reranker is honest about being
disabled, that a missing model fails with a message naming the remedy, and
that the ordering logic is deterministic.

`CrossEncoderReranker` is exercised with a stub model that returns fixed
scores. That proves the sort, the tie-break, the limit and the score/length
guard — all of which are ours. It proves nothing about relevance quality, and
is not reported as if it did. A test against the real weights would be marked
and skipped here exactly as the `real_embeddings` tests are.
"""

from __future__ import annotations

import uuid

import pytest

from app.services.retrieval.rerank.base import (
    RerankerUnavailableError,
    RerankOutcome,
)
from app.services.retrieval.rerank.cross_encoder import CrossEncoderReranker
from app.services.retrieval.rerank.factory import (
    DisabledReranker,
    build_reranker,
    clear_reranker_cache,
    get_reranker,
)

# Fixed ids so ordering assertions are readable and the tie-break is
# predictable: A < B < C by raw bytes.
ID_A = uuid.UUID("00000000-0000-0000-0000-0000000000aa")
ID_B = uuid.UUID("00000000-0000-0000-0000-0000000000bb")
ID_C = uuid.UUID("00000000-0000-0000-0000-0000000000cc")


class StubModel:
    """Stands in for `sentence_transformers.CrossEncoder`."""

    def __init__(self, scores: list[float]) -> None:
        self._scores = scores
        self.calls: list[dict[str, object]] = []

    def predict(self, pairs, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append({"pairs": pairs, **kwargs})
        return self._scores


def _with_stub(scores: list[float], **kwargs) -> CrossEncoderReranker:  # type: ignore[no-untyped-def]
    reranker = CrossEncoderReranker(model_name="stub/model", **kwargs)
    reranker._model = StubModel(scores)
    return reranker


class TestDisabled:
    """Disabled is a configuration, not a failure."""

    async def test_it_reports_that_nothing_was_applied(self) -> None:
        outcome = await DisabledReranker().rerank("fee", [(ID_A, "text")])
        assert outcome.applied is False
        assert outcome.items == ()

    async def test_it_never_supplies_a_substitute_score(self) -> None:
        """The failure this guards against: labelling an RRF score as a
        reranker score. A disabled reranker returns no items at all, so there
        is nothing for a caller to misread."""
        outcome = await DisabledReranker().rerank("fee", [(ID_A, "text"), (ID_B, "other")])
        assert all(item.score is None for item in outcome.items)
        assert outcome.model_name is None

    async def test_it_names_the_setting_that_turned_it_off(self) -> None:
        outcome = await DisabledReranker().rerank("fee", [(ID_A, "text")])
        assert outcome.reason is not None
        assert "AURA_RERANKER_PROVIDER" in outcome.reason

    def test_being_disabled_is_a_ready_state(self) -> None:
        """A health check must not call a deployment unhealthy for running
        without an optional model."""
        assert DisabledReranker().is_ready() is True


class TestOrdering:
    async def test_it_sorts_by_descending_score(self) -> None:
        reranker = _with_stub([0.1, 0.9, 0.5])
        outcome = await reranker.rerank("q", [(ID_A, "a"), (ID_B, "b"), (ID_C, "c")])

        assert outcome.applied is True
        assert [item.chunk_id for item in outcome.items] == [ID_B, ID_C, ID_A]
        assert [item.rank for item in outcome.items] == [1, 2, 3]

    async def test_it_overrides_the_input_order(self) -> None:
        """The point of reranking: the fused order is not the final order."""
        reranker = _with_stub([0.2, 0.8])
        outcome = await reranker.rerank("q", [(ID_A, "first in"), (ID_B, "second in")])
        assert outcome.items[0].chunk_id == ID_B

    async def test_equal_scores_break_ties_deterministically(self) -> None:
        """Identical scores must not produce a different order on a rerun."""
        reranker = _with_stub([0.5, 0.5, 0.5])
        first = await reranker.rerank("q", [(ID_C, "c"), (ID_A, "a"), (ID_B, "b")])
        second = await reranker.rerank("q", [(ID_B, "b"), (ID_C, "c"), (ID_A, "a")])

        assert [i.chunk_id for i in first.items] == [ID_A, ID_B, ID_C]
        assert [i.chunk_id for i in first.items] == [i.chunk_id for i in second.items]

    async def test_negative_scores_order_correctly(self) -> None:
        """Raw logits are frequently negative; sorting must not assume [0, 1]."""
        reranker = _with_stub([-8.0, -1.0, -4.0])
        outcome = await reranker.rerank("q", [(ID_A, "a"), (ID_B, "b"), (ID_C, "c")])
        assert [i.chunk_id for i in outcome.items] == [ID_B, ID_C, ID_A]

    async def test_scores_are_reported_raw(self) -> None:
        """Not squashed through a sigmoid: a logit is not a confidence, and
        presenting it as one would invite a false reading."""
        reranker = _with_stub([-3.25, 7.5])
        outcome = await reranker.rerank("q", [(ID_A, "a"), (ID_B, "b")])
        assert {item.score for item in outcome.items} == {-3.25, 7.5}


class TestLimits:
    async def test_the_limit_truncates_after_scoring(self) -> None:
        """Everything is scored, then cut — otherwise the limit would decide
        the ranking rather than the model."""
        reranker = _with_stub([0.1, 0.9, 0.5])
        outcome = await reranker.rerank("q", [(ID_A, "a"), (ID_B, "b"), (ID_C, "c")], limit=2)
        assert [i.chunk_id for i in outcome.items] == [ID_B, ID_C]

    async def test_no_limit_returns_everything(self) -> None:
        reranker = _with_stub([0.1, 0.9])
        outcome = await reranker.rerank("q", [(ID_A, "a"), (ID_B, "b")])
        assert len(outcome.items) == 2

    async def test_the_configured_batch_size_is_passed_through(self) -> None:
        reranker = _with_stub([0.1, 0.2], batch_size=4)
        await reranker.rerank("q", [(ID_A, "a"), (ID_B, "b")])
        assert reranker._model.calls[0]["batch_size"] == 4

    async def test_the_query_is_paired_with_every_passage(self) -> None:
        reranker = _with_stub([0.1, 0.2])
        await reranker.rerank("annual fee", [(ID_A, "a"), (ID_B, "b")])
        assert reranker._model.calls[0]["pairs"] == [["annual fee", "a"], ["annual fee", "b"]]


class TestFailureHandling:
    async def test_an_empty_shortlist_is_not_an_error(self) -> None:
        reranker = _with_stub([])
        outcome = await reranker.rerank("q", [])
        assert outcome.applied is False
        assert outcome.reason == "Nothing to rerank."

    async def test_an_empty_shortlist_does_not_load_the_model(self) -> None:
        """A query that retrieved nothing must not trigger a 2 GB load."""
        reranker = CrossEncoderReranker(model_name="stub/model")
        outcome = await reranker.rerank("q", [])
        assert outcome.applied is False
        assert reranker.is_ready() is False

    async def test_a_wrong_score_count_is_refused(self) -> None:
        """Rather than zipping short and silently dropping a passage."""
        reranker = _with_stub([0.5])
        with pytest.raises(RerankerUnavailableError, match="1 scores for 2 passages"):
            await reranker.rerank("q", [(ID_A, "a"), (ID_B, "b")])

    async def test_a_missing_model_names_the_remedy(self) -> None:
        """The weights are genuinely absent here, so this exercises the real
        load path, not a simulation of it."""
        reranker = CrossEncoderReranker(
            model_name="aura-test/definitely-not-a-real-model",
            allow_download=False,
        )
        with pytest.raises(RerankerUnavailableError) as exc:
            await reranker.rerank("q", [(ID_A, "a")])

        message = str(exc.value)
        assert "scripts/download_model.py --reranker" in message
        assert "AURA_RERANKER_PROVIDER=disabled" in message

    def test_readiness_does_not_trigger_a_load(self) -> None:
        reranker = CrossEncoderReranker(model_name="aura-test/not-real")
        assert reranker.is_ready() is False
        assert reranker._model is None


class TestFactory:
    def setup_method(self) -> None:
        clear_reranker_cache()

    def teardown_method(self) -> None:
        clear_reranker_cache()

    def test_the_default_configuration_is_disabled(self, test_settings) -> None:  # type: ignore[no-untyped-def]
        """Nothing enables a multi-gigabyte model by default."""
        assert test_settings.reranker_provider == "disabled"
        assert isinstance(build_reranker(test_settings), DisabledReranker)

    def test_cross_encoder_is_built_without_loading_weights(self, test_settings) -> None:  # type: ignore[no-untyped-def]
        settings = test_settings.model_copy(update={"reranker_provider": "cross_encoder"})
        reranker = build_reranker(settings)
        assert isinstance(reranker, CrossEncoderReranker)
        # Construction must stay cheap; the load happens on first use.
        assert reranker.is_ready() is False

    def test_the_configured_model_is_used_verbatim(self, test_settings) -> None:  # type: ignore[no-untyped-def]
        """No silent substitution of a smaller or more available model."""
        settings = test_settings.model_copy(
            update={
                "reranker_provider": "cross_encoder",
                "reranker_model_name": "BAAI/bge-reranker-v2-m3",
            }
        )
        reranker = build_reranker(settings)
        assert isinstance(reranker, CrossEncoderReranker)
        assert reranker.model_name == "BAAI/bge-reranker-v2-m3"

    def test_instances_are_shared_per_configuration(self, test_settings) -> None:  # type: ignore[no-untyped-def]
        assert get_reranker(test_settings) is get_reranker(test_settings)

    def test_a_different_configuration_gets_a_different_instance(self, test_settings) -> None:  # type: ignore[no-untyped-def]
        other = test_settings.model_copy(update={"reranker_provider": "cross_encoder"})
        assert get_reranker(test_settings) is not get_reranker(other)

    def test_clearing_the_cache_releases_the_instance(self, test_settings) -> None:  # type: ignore[no-untyped-def]
        first = get_reranker(test_settings)
        clear_reranker_cache()
        assert get_reranker(test_settings) is not first


class TestOutcomeContract:
    def test_an_unapplied_outcome_carries_a_reason(self) -> None:
        """`applied=False` without a reason would leave a caller unable to
        distinguish disabled from failed."""
        outcome = RerankOutcome(items=(), applied=False, provider="disabled", reason="off")
        assert outcome.applied is False
        assert outcome.reason == "off"

    def test_an_applied_outcome_needs_no_reason(self) -> None:
        outcome = RerankOutcome(items=(), applied=True, provider="cross_encoder")
        assert outcome.reason is None
