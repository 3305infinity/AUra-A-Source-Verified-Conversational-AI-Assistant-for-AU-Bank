"""Aggregate results without ever merging provenances.

The one invariant
-----------------
There is no overall score. Not a weighted one, not an average of averages,
not a "total" row. Every table in this module is grouped by provenance first,
and the AU Bank group prints `NOT RUN` with a count of zero rather than being
dropped for being empty — an absent row is easy to miss, and the whole point
is that it should not be.

Why intervals are printed next to every rate
--------------------------------------------
This dataset has 61 examples. One example is 1.6 percentage points, and a
category of three is a rate that can only take four values. A bare "0.96"
invites a reader to treat it as a measurement of the system rather than of 48
sentences someone wrote. The Wilson interval next to it makes the width of
what is actually known visible without anyone having to remember the
denominator.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evaluation.metrics import wilson_interval
from evaluation.runner import ExampleResult
from evaluation.schema import Dataset, Provenance

__all__ = ["CheckSummary", "render_report", "summarise", "write_results"]


@dataclass(frozen=True, slots=True)
class CheckSummary:
    name: str
    passed: int
    total: int

    @property
    def rate(self) -> float | None:
        """`None` when the check never applied — not 0.0. See `schemas/analytics.py`
        for the same rule and the same reason."""
        return self.passed / self.total if self.total else None

    @property
    def interval(self) -> tuple[float, float]:
        return wilson_interval(self.passed, self.total)

    def render(self, width: int = 34) -> str:
        if self.rate is None:
            return f"{self.name:<{width}}{'n/a':>8}   (did not apply)"
        low, high = self.interval
        return (
            f"{self.name:<{width}}{self.rate:>8.3f}   "
            f"[{low:.2f}, {high:.2f}]  {self.passed}/{self.total}"
        )


def _summarise_checks(results: list[ExampleResult]) -> list[CheckSummary]:
    passed: Counter[str] = Counter()
    total: Counter[str] = Counter()
    for result in results:
        for name, ok in result.checks.items():
            total[name] += 1
            if ok:
                passed[name] += 1
    return [CheckSummary(name, passed[name], total[name]) for name in sorted(total)]


def _mean_retrieval(results: list[ExampleResult]) -> dict[str, float]:
    sums: defaultdict[str, float] = defaultdict(float)
    counts: Counter[str] = Counter()
    for result in results:
        for name, value in result.retrieval.items():
            sums[name] += value
            counts[name] += 1
    return {name: sums[name] / counts[name] for name in sorted(sums) if counts[name]}


def _tally(results: list[ExampleResult], attribute: str) -> dict[str, dict[str, int]]:
    """Examples and full passes per value of `attribute`, within one provenance.

    Nested under provenance rather than computed across all results. With
    `au_bank` empty the two would print the same numbers today, which is
    exactly why this is worth getting right now: a flat tally would start
    averaging real AU Bank examples into the synthetic ones on the first day
    somebody adds one, and the row label would not change to say so.
    """
    tally: dict[str, dict[str, int]] = {}
    for result in results:
        entry = tally.setdefault(getattr(result, attribute), {"examples": 0, "passed": 0})
        entry["examples"] += 1
        entry["passed"] += 1 if result.passed else 0
    return dict(sorted(tally.items()))


def summarise(results: list[ExampleResult]) -> dict[str, Any]:
    """Everything the report prints, as data, for the JSON record."""
    groups: dict[str, list[ExampleResult]] = {p.value: [] for p in Provenance}
    for result in results:
        groups[result.provenance].append(result)

    def _group_summary(group: list[ExampleResult]) -> dict[str, Any]:
        return {
            "examples": len(group),
            "examples_fully_passed": sum(1 for r in group if r.passed),
            "errors": sum(1 for r in group if r.error),
            "checks": {
                check.name: {
                    "passed": check.passed,
                    "total": check.total,
                    "rate": check.rate,
                    "interval": list(check.interval),
                }
                for check in _summarise_checks(group)
            },
            "retrieval": _mean_retrieval(group),
        }

    return {
        "by_provenance": {name: _group_summary(group) for name, group in groups.items()},
        "by_category": {name: _tally(group, "category") for name, group in groups.items()},
        "by_language": {name: _tally(group, "language") for name, group in groups.items()},
    }


def _render_group(name: str, results: list[ExampleResult], meaning: str) -> list[str]:
    lines = ["", f"--- {name} ---", f"    {meaning}"]

    if not results:
        lines += [
            "",
            "    0 examples. NOT RUN.",
            "    No result in this report describes AU Bank answer accuracy.",
        ]
        return lines

    fully = sum(1 for r in results if r.passed)
    errors = sum(1 for r in results if r.error)
    lines += ["", f"    {len(results)} examples, {fully} with every check passing"]
    if errors:
        lines.append(f"    {errors} could not be run at all (see per-example results)")
    lines.append("")

    for check in _summarise_checks(results):
        lines.append(f"    {check.render()}")

    retrieval = _mean_retrieval(results)
    if retrieval:
        lines += ["", "    Retrieval (mean over examples with known relevant passages)"]
        for metric, value in retrieval.items():
            lines.append(f"      {metric:<32}{value:>8.3f}")

    return lines


def _render_tally(title: str, tallies: dict[str, dict[str, dict[str, int]]]) -> list[str]:
    """One block per provenance, never one table across all of them.

    An empty provenance prints its heading and `no examples` rather than being
    skipped, for the same reason `_render_group` does: a reader has to be able
    to see that AU Bank was not measured, and an omitted heading does not show
    anyone anything.
    """
    lines = ["", f"--- {title}, within each provenance ---"]
    for provenance in Provenance:
        rows = tallies.get(provenance.value, {})
        lines += ["", f"  {provenance.value}"]
        if not rows:
            lines.append("    no examples")
            continue
        for key, entry in rows.items():
            rate = entry["passed"] / entry["examples"]
            low, high = wilson_interval(entry["passed"], entry["examples"])
            lines.append(
                f"    {key:<28}{rate:>8.3f}   [{low:.2f}, {high:.2f}]  "
                f"{entry['passed']}/{entry['examples']}"
            )
    return lines


def render_report(
    dataset: Dataset,
    results: list[ExampleResult],
    *,
    settings_note: str,
    bedrock_status: str,
) -> str:
    """The human-readable report. ASCII only.

    This is printed to a Windows console whose default code page renders an em
    dash as a replacement character, and a mangled disclaimer is a disclaimer
    people stop reading.
    """
    banner = "=" * 78
    meanings = dataset.manifest.get("provenance_meaning", {})

    lines = [
        banner,
        "AURA EVALUATION REPORT - RESULTS ARE SEPARATED BY PROVENANCE",
        banner,
        f"Dataset:    v{dataset.version.lstrip('v')} ({len(dataset)} examples)",
        f"Run at:     {datetime.now(UTC).isoformat(timespec='seconds')}",
        f"Config:     {settings_note}",
        f"Bedrock:    {bedrock_status}",
        "",
        "There is no overall score in this report, by design. A synthetic",
        "benchmark can show that the evaluation code works. It cannot show",
        "that AUra answers AU Bank questions correctly.",
    ]

    for provenance in (
        Provenance.AU_BANK,
        Provenance.SYNTHETIC_TESTBANK,
        Provenance.HAND_AUTHORED,
    ):
        group = [r for r in results if r.provenance == provenance.value]
        lines += _render_group(provenance.value, group, meanings.get(provenance.value, ""))

    summary = summarise(results)
    lines += _render_tally("by category", summary["by_category"])
    lines += _render_tally("by language", summary["by_language"])

    failed = [r for r in results if not r.passed]
    lines += ["", f"--- failures ({len(failed)}) ---", ""]
    if not failed:
        lines.append("    none")
    for result in failed:
        lines.append(f"    {result.example_id} [{result.provenance}] -> {result.actual_state}")
        if result.error:
            lines.append(f"        ERROR {result.error}")
        for failure in result.failures:
            lines.append(f"        {failure}")

    lines += [
        "",
        banner,
        "Figures above under 'synthetic_testbank' describe invented sentences",
        "about a bank that does not exist. Figures under 'hand_authored'",
        "describe refusals with nothing indexed. Neither is an AU Bank",
        "accuracy measurement, and they are not averaged together.",
        banner,
    ]
    return "\n".join(lines)


def write_results(
    directory: Path,
    dataset: Dataset,
    results: list[ExampleResult],
    report_text: str,
    *,
    metadata: dict[str, Any],
) -> None:
    """Preserve the raw per-example output alongside the aggregate.

    Request W asks for per-example results to be preserved, and the reason is
    practical: an aggregate that moved is unactionable without the examples
    that moved it. `results.jsonl` is one line per example including the
    answer text, so a regression can be read rather than reproduced.
    """
    directory.mkdir(parents=True, exist_ok=True)

    with (directory / "results.jsonl").open("w", encoding="utf-8") as handle:
        for result in results:
            handle.write(json.dumps(result.to_json(), ensure_ascii=False) + "\n")

    (directory / "report.txt").write_text(report_text + "\n", encoding="utf-8")

    (directory / "summary.json").write_text(
        json.dumps(
            {
                "dataset_version": dataset.version,
                "dataset_manifest": dataset.manifest,
                "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
                **metadata,
                **summarise(results),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
