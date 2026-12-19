"""The evaluation dataset has to be trustworthy before its results are.

Everything here runs without a database, a model or a network. These are
properties of the dataset itself — the ones that, if they broke, would make a
report quietly wrong rather than visibly broken.

The one that matters most is provenance. Request W's central rule is that a
synthetic result must never be reported as an AU Bank result, and the only
durable way to keep that true is to make the dataset incapable of expressing
the mistake.
"""

from __future__ import annotations

import json

import pytest
from evaluation.corpora import CORPORA, NO_CORPUS, chunk_keys_of
from evaluation.schema import (
    ABSTAINING_STATES,
    CATEGORIES,
    DATASETS_ROOT,
    DatasetError,
    Provenance,
    load_dataset,
)


@pytest.fixture(scope="module")
def dataset():  # type: ignore[no-untyped-def]
    return load_dataset("v1")


class TestTheDatasetLoads:
    def test_it_parses_and_is_not_empty(self, dataset):  # type: ignore[no-untyped-def]
        assert len(dataset) > 0

    def test_every_id_is_unique(self, dataset):  # type: ignore[no-untyped-def]
        """Duplicate ids silently overwrite each other in any per-example map."""
        ids = [example.id for example in dataset]
        assert len(ids) == len(set(ids))

    def test_the_manifest_counts_match_the_files(self, dataset):  # type: ignore[no-untyped-def]
        """A manifest nobody checks is a number a reader will quote anyway."""
        assert dataset.manifest["provenance_counts"] == dataset.provenance_counts

    def test_every_category_used_is_a_declared_one(self, dataset):  # type: ignore[no-untyped-def]
        assert {example.category for example in dataset} <= CATEGORIES


class TestProvenanceCannotBeMisreported:
    def test_the_au_bank_slot_exists_and_is_empty(self, dataset):  # type: ignore[no-untyped-def]
        """Empty on purpose, and visible.

        No authorised AU Bank corpus has been ingested. The file exists so
        that the absence appears in the dataset and in every report generated
        from it, rather than being something a reader has to notice is
        missing.
        """
        assert dataset.manifest["provenance_counts"]["au_bank"] == 0
        assert dataset.by_provenance(Provenance.AU_BANK) == ()

        path = DATASETS_ROOT / "v1" / "au_bank.jsonl"
        assert path.is_file(), "the slot must exist even while it is empty"
        body = path.read_text(encoding="utf-8")
        assert all(
            not line.strip() or line.strip().startswith("//") for line in body.splitlines()
        ), "au_bank.jsonl holds examples; they must be verified against real documents first"

    def test_hand_authored_examples_depend_on_no_corpus(self, dataset):  # type: ignore[no-untyped-def]
        """Provenance follows the evidence, not who typed the question.

        A question scored against Testbank fixtures is a statement about those
        fixtures however it was written, so it belongs in the synthetic group.
        """
        for example in dataset.by_provenance(Provenance.HAND_AUTHORED):
            assert example.corpus == NO_CORPUS, example.id

    def test_synthetic_examples_name_the_fixtures_they_are_scored_against(self, dataset):  # type: ignore[no-untyped-def]
        for example in dataset.by_provenance(Provenance.SYNTHETIC_TESTBANK):
            assert example.corpus in CORPORA, example.id

    def test_a_hand_authored_example_with_a_corpus_is_rejected(self, tmp_path):  # type: ignore[no-untyped-def]
        """The rule is enforced at load, not merely documented."""
        _write_dataset(
            tmp_path,
            {
                "id": "x-1",
                "provenance": "hand_authored",
                "category": "general_faq",
                "language": "en",
                "corpus": "general",
                "question": "What is the fee?",
                "expected_state": "insufficient_evidence",
            },
        )
        with pytest.raises(DatasetError, match="synthetic_testbank"):
            load_dataset("v1", root=tmp_path)


class TestGroundTruthIsInternallyConsistent:
    def test_every_relevant_chunk_exists_in_its_corpus(self, dataset):  # type: ignore[no-untyped-def]
        """A typo'd chunk key is a recall of zero that looks like a retrieval bug."""
        for example in dataset:
            known = chunk_keys_of(example.corpus)
            for key in example.relevant_chunks:
                assert key in known, f"{example.id}: {key!r} not in {example.corpus!r}"

    def test_expected_citations_are_a_subset_of_relevant_chunks(self, dataset):  # type: ignore[no-untyped-def]
        """A citation to a passage that does not answer the question is not a
        correct citation, so the dataset must not be able to ask for one."""
        for example in dataset:
            assert set(example.expected_citations) <= set(example.relevant_chunks), example.id

    def test_answerable_examples_carry_retrieval_ground_truth(self, dataset):  # type: ignore[no-untyped-def]
        for example in dataset:
            if example.is_answerable:
                assert example.relevant_chunks, example.id

    def test_nothing_is_expected_to_be_answered_from_an_empty_index(self, dataset):  # type: ignore[no-untyped-def]
        for example in dataset:
            if example.corpus == NO_CORPUS:
                assert example.expected_state in ABSTAINING_STATES, example.id

    def test_a_partial_answer_must_say_what_is_missing(self, dataset):  # type: ignore[no-untyped-def]
        for example in dataset:
            if example.expected_state == "partial":
                assert (
                    example.expected_unanswered or example.expects_unresolved_reference
                ), example.id

    def test_an_unknown_chunk_key_is_rejected(self, tmp_path):  # type: ignore[no-untyped-def]
        _write_dataset(
            tmp_path,
            {
                "id": "x-1",
                "provenance": "synthetic_testbank",
                "category": "general_faq",
                "language": "en",
                "corpus": "general",
                "question": "What is the fee?",
                "expected_state": "answered",
                "relevant_chunks": ["no-such-chunk"],
            },
        )
        with pytest.raises(DatasetError, match="no-such-chunk"):
            load_dataset("v1", root=tmp_path)

    def test_a_malformed_line_fails_the_load_rather_than_being_skipped(self, tmp_path):  # type: ignore[no-untyped-def]
        """Skipping is worse than failing.

        A benchmark that drops what it cannot parse reports a score over a
        smaller set than the reader believes they are looking at.
        """
        base = tmp_path / "v1"
        base.mkdir(parents=True)
        (base / "manifest.json").write_text(
            json.dumps({"version": "v1", "files": ["a.jsonl"]}), encoding="utf-8"
        )
        (base / "a.jsonl").write_text('{"id": "broken"', encoding="utf-8")
        with pytest.raises(DatasetError):
            load_dataset("v1", root=tmp_path)


class TestCoverageRequestWAsksFor:
    def test_all_three_languages_are_represented(self, dataset):  # type: ignore[no-untyped-def]
        assert {example.language for example in dataset} == {"en", "hi", "hi_latn"}

    @pytest.mark.parametrize(
        "category",
        [
            "general_faq",
            "savings_account",
            "fixed_deposit",
            "recurring_deposit",
            "debit_card",
            "credit_card",
            "loans",
            "fees_and_charges",
            "eligibility_and_documents",
            "minimum_balance",
            "interest_rates",
            "product_comparison",
            "effective_dates",
            "conflicting_sources",
            "missing_evidence",
            "out_of_scope",
            "multi_turn",
            "adversarial",
        ],
    )
    def test_each_named_category_has_at_least_one_example(self, dataset, category):  # type: ignore[no-untyped-def]
        """Named one by one rather than as a set comparison, so a gap says
        which category is missing instead of printing two sets to diff."""
        assert any(example.category == category for example in dataset), category

    def test_both_sides_of_conflict_detection_are_covered(self, dataset):  # type: ignore[no-untyped-def]
        """Precision needs cases that must NOT be reported as conflicts.

        Measuring recall alone would reward a detector that flags every pair
        of differing numbers, which on a real schedule of charges is every
        pair.
        """
        assert any(e.has_conflict for e in dataset)
        assert any(not e.has_conflict and e.is_answerable for e in dataset)

    def test_abstention_is_measured_in_every_language(self, dataset):  # type: ignore[no-untyped-def]
        abstaining = {e.language for e in dataset if e.expected_state in ABSTAINING_STATES}
        assert abstaining == {"en", "hi", "hi_latn"}


def _write_dataset(tmp_path, *examples):  # type: ignore[no-untyped-def]
    base = tmp_path / "v1"
    base.mkdir(parents=True)
    (base / "manifest.json").write_text(
        json.dumps({"version": "v1", "files": ["a.jsonl"]}), encoding="utf-8"
    )
    (base / "a.jsonl").write_text(
        "\n".join(json.dumps(example) for example in examples), encoding="utf-8"
    )
