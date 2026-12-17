"""Evidence sufficiency and abstention.

The central claims under test:

* "nothing found" and "something found but weak" stay distinguishable, because
  they call for different responses;
* a high similarity score is reported as topical strength and never as
  correctness;
* missing citation metadata is reported, never filled in;
* the thresholds announce that they are uncalibrated.
"""

from __future__ import annotations

import uuid
from datetime import date

from app.services.retrieval.base import RetrievalMethod
from app.services.retrieval.evidence import (
    AbstentionReason,
    Evidence,
    EvidenceStrength,
    SufficiencyThresholds,
    assess_evidence,
)

THRESHOLDS = SufficiencyThresholds()


def _evidence(
    *,
    dense: float | None = 0.80,
    rrf: float = 0.03,
    url: str | None = "https://testbank.invalid/fees",
    title: str | None = "Testbank Fees (synthetic)",
    effective: date | None = date(2026, 4, 1),
) -> Evidence:
    """Synthetic evidence. 'Testbank' is fictional; nothing here is AU Bank."""
    return Evidence(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        content="The annual maintenance fee is 199 rupees.",
        source_url=url,
        document_title=title,
        effective_date=effective,
        dense_score=dense,
        rrf_score=rrf,
        retrieved_by=(RetrievalMethod.DENSE,),
    )


class TestNoEvidence:
    def test_an_empty_result_set_abstains_with_no_results(self):
        assessment = assess_evidence([], THRESHOLDS)

        assert assessment.should_abstain
        assert assessment.reason is AbstentionReason.NO_RESULTS
        assert assessment.strength is EvidenceStrength.NONE
        assert assessment.result_count == 0

    def test_no_results_does_not_mean_the_answer_is_no(self):
        """The explanation has to say this, or a caller will imply it."""
        assessment = assess_evidence([], THRESHOLDS)
        assert "not that the answer is negative" in assessment.explanation

    def test_an_empty_query_is_its_own_reason(self):
        """Distinct from NO_RESULTS: nothing was even looked for."""
        assessment = assess_evidence([], THRESHOLDS, query_was_empty=True)
        assert assessment.reason is AbstentionReason.EMPTY_QUERY
        assert assessment.result_count == 0


class TestWeakEvidence:
    def test_results_below_the_floor_abstain_as_weak_not_as_absent(self):
        """The distinction that makes the two reasons worth separating."""
        assessment = assess_evidence([_evidence(dense=0.20)], THRESHOLDS)

        assert assessment.should_abstain
        assert assessment.reason is AbstentionReason.WEAK_EVIDENCE
        assert assessment.reason is not AbstentionReason.NO_RESULTS
        # Something *was* retrieved, and the assessment says so.
        assert assessment.result_count == 1
        assert assessment.best_dense_score == 0.20

    def test_mid_range_scores_are_weak_rather_than_sufficient(self):
        """Above the floor, below the strong bar: found, not answerable."""
        assessment = assess_evidence([_evidence(dense=0.40)], THRESHOLDS)

        assert assessment.strength is EvidenceStrength.WEAK
        assert assessment.should_abstain
        assert assessment.strong_count == 0

    def test_weak_evidence_is_reported_not_completed(self):
        assessment = assess_evidence([_evidence(dense=0.40)], THRESHOLDS)
        assert "not in the corpus" in assessment.explanation

    def test_below_the_minimum_result_count_is_its_own_reason(self):
        strict = SufficiencyThresholds(min_results=3)
        assessment = assess_evidence([_evidence(), _evidence()], strict)

        assert assessment.reason is AbstentionReason.BELOW_MINIMUM_RESULTS
        assert assessment.should_abstain


class TestSufficientEvidence:
    def test_a_strong_result_does_not_abstain(self):
        assessment = assess_evidence([_evidence(dense=0.85)], THRESHOLDS)

        assert not assessment.should_abstain
        assert assessment.strength is EvidenceStrength.SUFFICIENT
        assert assessment.reason is AbstentionReason.NONE
        assert assessment.strong_count == 1

    def test_sufficiency_claims_topical_match_and_not_correctness(self):
        """A confidently wrong passage scores exactly like a right one."""
        assessment = assess_evidence([_evidence(dense=0.97)], THRESHOLDS)

        assert "not verified correctness" in assessment.explanation
        assert "correct" not in assessment.explanation.replace("correctness", "")

    def test_partial_evidence_is_counted_rather_than_rounded_up(self):
        """Some strong, some weak is the normal case, and is reported as such."""
        assessment = assess_evidence(
            [_evidence(dense=0.88), _evidence(dense=0.41), _evidence(dense=0.39)],
            THRESHOLDS,
        )

        assert not assessment.should_abstain
        assert assessment.result_count == 3
        assert assessment.strong_count == 1

    def test_a_keyword_only_hit_can_count_as_strong(self):
        """No dense score is not the same as a bad dense score.

        An exact-match keyword hit the embedding missed must not be treated as
        weak merely for lacking a similarity number.
        """
        keyword_only = Evidence(
            chunk_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            owner_id=uuid.uuid4(),
            content="Account number format: XXXX-XXXX.",
            dense_score=None,
            rrf_score=1 / 61,
            retrieved_by=(RetrievalMethod.KEYWORD,),
            source_url="https://testbank.invalid/x",
            document_title="Testbank (synthetic)",
            effective_date=date(2026, 1, 1),
        )
        assessment = assess_evidence([keyword_only], THRESHOLDS)

        assert assessment.strong_count == 1
        assert not assessment.should_abstain


class TestCitationIntegrity:
    def test_a_missing_url_is_reported_as_a_gap(self):
        item = _evidence(url=None)

        assert "source_url" in item.citation_gaps
        assert not item.is_citable

    def test_every_missing_field_is_named(self):
        item = _evidence(url=None, title=None, effective=None)
        assert set(item.citation_gaps) == {"source_url", "document_title", "effective_date"}

    def test_complete_metadata_has_no_gaps(self):
        assert _evidence().citation_gaps == ()
        assert _evidence().is_citable

    def test_gaps_surface_on_the_assessment_deduplicated(self):
        assessment = assess_evidence(
            [_evidence(url=None), _evidence(url=None), _evidence(title=None)],
            THRESHOLDS,
        )
        assert sorted(assessment.citation_gaps) == ["document_title", "source_url"]

    def test_nothing_fills_in_a_missing_url(self):
        """The failure this guards against is inventing a plausible link."""
        item = _evidence(url=None, title="Testbank Fees (synthetic)")
        assert item.source_url is None

    def test_evidence_is_untrusted_by_default(self):
        """Retrieved text is data. A prompt builder must see that on the item."""
        assert _evidence().untrusted is True


class TestThresholdHonesty:
    def test_every_assessment_declares_the_thresholds_uncalibrated(self):
        """No reader should have to go looking for whether these were validated."""
        for assessment in (
            assess_evidence([], THRESHOLDS),
            assess_evidence([_evidence(dense=0.1)], THRESHOLDS),
            assess_evidence([_evidence(dense=0.9)], THRESHOLDS),
        ):
            assert assessment.thresholds_calibrated is False

    def test_thresholds_are_configurable_rather_than_hardcoded(self):
        permissive = SufficiencyThresholds(min_dense_similarity=0.0, weak_dense_similarity=0.1)
        strict = SufficiencyThresholds(min_dense_similarity=0.9, weak_dense_similarity=0.95)
        item = [_evidence(dense=0.5)]

        assert not assess_evidence(item, permissive).should_abstain
        assert assess_evidence(item, strict).should_abstain
