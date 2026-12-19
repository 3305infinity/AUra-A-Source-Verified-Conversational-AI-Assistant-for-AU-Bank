"""The reporting layer's job is to refuse to average the wrong things.

`evaluation/report.py` is the last place a provenance boundary can be lost.
Everything upstream of it labels examples carefully; if this module merges them
into one rate, every one of those labels was decorative. These tests are
written against that single obligation rather than against the formatting.

The AU Bank group is empty today, so most of these assertions would also pass
against a report that merged everything. They are written with a populated
`au_bank` group on purpose: the day a real AU Bank example exists is the day
the merge would start producing a wrong number, and that is far too late to
find out that nothing was watching.
"""

from __future__ import annotations

import pytest
from evaluation.report import CheckSummary, render_report, summarise
from evaluation.runner import ExampleResult
from evaluation.schema import Dataset, Provenance


def result(
    example_id: str,
    provenance: Provenance,
    *,
    category: str = "general_faq",
    language: str = "en",
    checks: dict[str, bool] | None = None,
    retrieval: dict[str, float] | None = None,
    error: str | None = None,
) -> ExampleResult:
    return ExampleResult(
        example_id=example_id,
        provenance=provenance.value,
        category=category,
        language=language,
        checks=dict(checks or {"state_exact": True}),
        retrieval=dict(retrieval or {}),
        error=error,
    )


def dataset() -> Dataset:
    return Dataset(
        version="vtest",
        examples=(),
        manifest={
            "provenance_meaning": {
                "au_bank": "real documents",
                "synthetic_testbank": "invented fixtures",
                "hand_authored": "refusals with nothing indexed",
            }
        },
    )


def render(results: list[ExampleResult]) -> str:
    return render_report(
        dataset(),
        results,
        settings_note="provider=extractive",
        bedrock_status="NOT RUN",
    )


class TestProvenancesAreNeverMerged:
    """The one rule. Everything else in this file is detail."""

    def test_a_perfect_synthetic_group_cannot_lift_a_failing_real_one(self) -> None:
        """The specific number Request W forbids.

        Nine synthetic passes and one AU Bank failure average to 0.900. A
        reader who sees 0.900 anywhere in this report has been told that AUra
        answers real AU Bank questions correctly nine times in ten, which is
        not something this run measured.
        """
        results = [result(f"st-{i}", Provenance.SYNTHETIC_TESTBANK) for i in range(9)]
        results.append(
            result("au-1", Provenance.AU_BANK, checks={"state_exact": False}),
        )

        summary = summarise(results)
        au = summary["by_provenance"]["au_bank"]
        synthetic = summary["by_provenance"]["synthetic_testbank"]

        assert au["examples"] == 1
        assert au["examples_fully_passed"] == 0
        assert synthetic["examples"] == 9
        assert synthetic["examples_fully_passed"] == 9
        assert "0.900" not in render(results)

    def test_the_category_tally_is_nested_under_provenance(self) -> None:
        """Two examples in one category from two provenances stay apart.

        A flat `{"savings_account": ...}` tally reads as a property of the
        category. It is a property of the corpus the category was scored
        against, and those are different corpora.
        """
        results = [
            result("st-1", Provenance.SYNTHETIC_TESTBANK, category="savings_account"),
            result(
                "au-1",
                Provenance.AU_BANK,
                category="savings_account",
                checks={"state_exact": False},
            ),
        ]

        by_category = summarise(results)["by_category"]

        assert by_category["synthetic_testbank"]["savings_account"] == {
            "examples": 1,
            "passed": 1,
        }
        assert by_category["au_bank"]["savings_account"] == {"examples": 1, "passed": 0}

    def test_the_language_tally_is_nested_under_provenance(self) -> None:
        results = [
            result("st-1", Provenance.SYNTHETIC_TESTBANK, language="hi"),
            result("ha-1", Provenance.HAND_AUTHORED, language="hi"),
        ]

        by_language = summarise(results)["by_language"]

        assert by_language["synthetic_testbank"]["hi"]["examples"] == 1
        assert by_language["hand_authored"]["hi"]["examples"] == 1

    def test_no_total_or_overall_key_exists(self) -> None:
        """There is nothing for a dashboard to pick up by accident.

        The absence is the feature: a consumer that wants a headline number
        has to compute it, and in computing it has to name the provenances it
        is merging.
        """
        summary = summarise([result("st-1", Provenance.SYNTHETIC_TESTBANK)])

        assert set(summary) == {"by_provenance", "by_category", "by_language"}
        for section in summary.values():
            assert set(section) <= {p.value for p in Provenance}

    def test_retrieval_means_are_per_provenance(self) -> None:
        results = [
            result("st-1", Provenance.SYNTHETIC_TESTBANK, retrieval={"mrr": 1.0}),
            result("au-1", Provenance.AU_BANK, retrieval={"mrr": 0.0}),
        ]

        by_provenance = summarise(results)["by_provenance"]

        assert by_provenance["synthetic_testbank"]["retrieval"]["mrr"] == 1.0
        assert by_provenance["au_bank"]["retrieval"]["mrr"] == 0.0


class TestAnEmptyGroupIsVisible:
    """Silence about AU Bank is the failure mode this phase is most exposed to."""

    def test_au_bank_prints_not_run_rather_than_being_dropped(self) -> None:
        report = render([result("st-1", Provenance.SYNTHETIC_TESTBANK)])

        assert "--- au_bank ---" in report
        assert "0 examples. NOT RUN." in report
        assert "No result in this report describes AU Bank answer accuracy." in report

    def test_an_empty_group_keeps_its_heading_in_the_tallies(self) -> None:
        report = render([result("st-1", Provenance.SYNTHETIC_TESTBANK)])

        category_block = report.split("--- by category")[1].split("--- by language")[0]
        assert "au_bank" in category_block
        assert "no examples" in category_block

    def test_the_report_says_there_is_no_overall_score(self) -> None:
        report = render([result("st-1", Provenance.SYNTHETIC_TESTBANK)])

        assert "There is no overall score in this report, by design." in report

    def test_the_report_is_ascii(self) -> None:
        """It is printed to a console that renders an em dash as a box.

        A mangled disclaimer is a disclaimer people stop reading.
        """
        report = render(
            [
                result("st-1", Provenance.SYNTHETIC_TESTBANK, language="hi"),
                result("ha-1", Provenance.HAND_AUTHORED),
            ]
        )

        report.encode("ascii")


class TestChecksThatDidNotApplyAreNotFailures:
    def test_a_check_absent_from_an_example_does_not_count_against_it(self) -> None:
        """Adding an example without citations must not move citation accuracy.

        This is what lets the dataset grow without every new example silently
        diluting an unrelated metric.
        """
        results = [
            result("st-1", Provenance.SYNTHETIC_TESTBANK, checks={"every_claim_cited": True}),
            result("st-2", Provenance.SYNTHETIC_TESTBANK, checks={"state_exact": True}),
        ]

        checks = summarise(results)["by_provenance"]["synthetic_testbank"]["checks"]

        assert checks["every_claim_cited"] == {
            "passed": 1,
            "total": 1,
            "rate": 1.0,
            "interval": pytest.approx([0.2065, 1.0], abs=0.001),
        }

    def test_a_check_that_never_ran_has_no_rate_rather_than_zero(self) -> None:
        summary = CheckSummary("conflict_detected", 0, 0)

        assert summary.rate is None
        assert "did not apply" in summary.render()

    def test_an_errored_example_fails_without_claiming_its_checks_passed(self) -> None:
        errored = result("st-1", Provenance.SYNTHETIC_TESTBANK, error="connection refused")

        assert not errored.passed
        group = summarise([errored])["by_provenance"]["synthetic_testbank"]
        assert group["errors"] == 1
        assert group["examples_fully_passed"] == 0


class TestFailuresAreReportedNotJustAggregated:
    def test_every_failing_example_is_listed_by_id_with_its_reasons(self) -> None:
        """Request W asks for failures, not only aggregates.

        An aggregate that moved is unactionable without the examples that
        moved it.
        """
        failing = result("st-7", Provenance.SYNTHETIC_TESTBANK)
        failing.record("required_facts", False, "missing ['6.25']")

        report = render([failing])

        assert "--- failures (1) ---" in report
        assert "st-7" in report
        assert "required_facts: missing ['6.25']" in report

    def test_a_clean_run_says_none_rather_than_printing_an_empty_block(self) -> None:
        report = render([result("st-1", Provenance.SYNTHETIC_TESTBANK)])

        assert "--- failures (0) ---" in report
        assert "    none" in report


class TestIntervalsAccompanyEveryRate:
    def test_a_rate_is_never_printed_without_its_denominator(self) -> None:
        """Three examples is a rate that can take four values.

        A bare 1.000 invites a reader to treat it as a measurement of the
        system rather than of three sentences someone wrote.
        """
        results = [result(f"st-{i}", Provenance.SYNTHETIC_TESTBANK) for i in range(3)]

        line = next(
            row for row in render(results).splitlines() if row.strip().startswith("state_exact")
        )

        assert "1.000" in line
        assert "3/3" in line
        assert "[0.44, 1.00]" in line
