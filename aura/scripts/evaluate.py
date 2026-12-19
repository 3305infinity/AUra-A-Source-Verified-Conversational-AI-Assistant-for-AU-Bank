"""Run the AUra evaluation dataset. The one documented command.

    python scripts/evaluate.py
    python scripts/evaluate.py --verbose
    python scripts/evaluate.py --real-embeddings      # needs BGE-M3 weights
    python scripts/evaluate.py --no-baselines         # skip the mode comparison
    python scripts/evaluate.py --out evaluation/results/my-run

READ THIS BEFORE QUOTING A NUMBER FROM IT
-----------------------------------------
This report has **no overall score**, deliberately. Results are grouped by
provenance and never averaged across groups:

* `au_bank` is empty and prints NOT RUN. No authorised AU Bank corpus has been
  ingested; every crawl attempt returns HTTP 403 from the bank's WAF, and
  evading it is out of bounds. See docs/corpus.md.
* `synthetic_testbank` describes invented sentences about a bank that does not
  exist. It measures whether the retrieval, grounding, citation, conflict and
  abstention machinery works. It measures nothing about AU Bank.
* `hand_authored` describes refusals with nothing indexed at all.

Exit status is 1 when any example fails, so this is usable in CI as a
regression gate. It is not a quality gate: on this dataset a drop is always
worth reading, and a perfect score never means the system is ready.

The evaluation writes fixture rows to a real database inside a transaction
that is always rolled back. It never touches conversations, messages or
feedback, so persisted production data is not modified.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "apps" / "api"))
sys.path.insert(0, str(_ROOT))

from evaluation.baselines import render_baselines, run_baselines  # noqa: E402
from evaluation.report import render_report, write_results  # noqa: E402
from evaluation.runner import run_dataset  # noqa: E402
from evaluation.schema import load_dataset  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.session import dispose_engine, get_sessionmaker, init_engine  # noqa: E402


def _bedrock_status(settings) -> str:  # type: ignore[no-untyped-def]
    """Whether a real Bedrock invocation happened. Never guessed.

    Request W asks for Bedrock to be reported as NOT RUN if it is unavailable,
    and specifically not fabricated. The check is for a configured model id,
    which is the thing without which `Converse` cannot be called at all.
    """
    if settings.answer_provider != "bedrock":
        return f"NOT RUN - answer_provider is '{settings.answer_provider}', which calls no model"
    if not getattr(settings, "bedrock_model_id", None):
        return "NOT RUN - answer_provider is 'bedrock' but no model id is configured"
    return f"configured: {settings.bedrock_model_id} (invocation attempted)"


async def run(args: argparse.Namespace) -> int:
    dataset = load_dataset(args.dataset)

    updates: dict[str, object] = {
        # The extractive provider quotes evidence and cannot fabricate. It is
        # the configured default and the only provider available here.
        "answer_provider": "extractive",
        # The fake embedding provider is a deterministic hash whose cosine
        # similarities are arbitrary and frequently negative, so the real
        # floor would abstain before the answer layer was ever reached and
        # every example would pass or fail for the wrong reason. This removes
        # a ranking gate, not a security control: tenant, approval and
        # active-version filtering are untouched.
        "evidence_min_dense_similarity": -1.0,
        "evidence_weak_dense_similarity": -1.0,
    }
    if args.real_embeddings:
        updates["embedding_provider"] = "bge_m3"

    settings = get_settings().model_copy(update=updates)
    settings_note = (
        f"provider={settings.answer_provider}, embeddings={settings.embedding_provider}, "
        f"top_k={args.top_k}, similarity floor removed"
    )

    init_engine(settings)
    try:
        sessionmaker = get_sessionmaker()

        if args.verbose:
            print("--- examples ---")
        results = await run_dataset(
            sessionmaker, settings, dataset, top_k=args.top_k, verbose=args.verbose
        )

        baselines = []
        if not args.no_baselines:
            baselines = await run_baselines(sessionmaker, settings, dataset, top_k=args.top_k)
    finally:
        await dispose_engine()

    report = render_report(
        dataset,
        results,
        settings_note=settings_note,
        bedrock_status=_bedrock_status(settings),
    )
    if baselines:
        report += "\n" + render_baselines(baselines, embedding_provider=settings.embedding_provider)

    print(report)

    out = Path(args.out) if args.out else _ROOT / "evaluation" / "results" / _stamp()
    write_results(
        out,
        dataset,
        results,
        report,
        metadata={
            "settings": settings_note,
            "bedrock": _bedrock_status(settings),
            "embedding_provider": settings.embedding_provider,
            "answer_provider": settings.answer_provider,
            "top_k": args.top_k,
            "baselines": [b.as_dict() for b in baselines],
        },
    )
    print(f"\nPer-example results written to {out}")

    return 1 if any(not r.passed for r in results) else 0


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the AUra evaluation dataset. Results are reported per provenance "
            "and are NOT an AU Bank benchmark."
        )
    )
    parser.add_argument("--dataset", default="v1", help="Dataset version directory.")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument(
        "--real-embeddings",
        action="store_true",
        help="Use BGE-M3. Required for any dense or hybrid number you intend to interpret.",
    )
    parser.add_argument(
        "--no-baselines",
        action="store_true",
        help="Skip the keyword/dense/hybrid comparison, which triples retrieval work.",
    )
    parser.add_argument("--verbose", action="store_true", help="Print per-example outcomes.")
    parser.add_argument("--out", default=None, help="Directory for per-example results.")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
