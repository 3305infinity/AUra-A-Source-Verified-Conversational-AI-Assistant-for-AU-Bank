"""Measure retrieval quality against the synthetic fixture corpus.

    python scripts/evaluate_retrieval.py                 # fake embeddings
    python scripts/evaluate_retrieval.py --real-embeddings
    python scripts/evaluate_retrieval.py --real-embeddings --rerank

READ THIS BEFORE QUOTING A NUMBER FROM IT
-----------------------------------------
Every figure this script prints describes **eleven invented sentences about a
bank that does not exist.** It is not a measurement of AU Bank retrieval
accuracy, and it cannot become one until an authorised corpus and a question
set written by someone who knows the real documents both exist.

What it is genuinely useful for:

* **Regression detection.** If a change drops Recall@5 from 1.00 to 0.78 on a
  fixed corpus, something broke. That signal is real regardless of how
  artificial the corpus is.
* **Comparing configurations.** Keyword-only against dense-only against
  hybrid, on identical inputs. The *ordering* of those results carries over
  to a real corpus far better than the absolute values do.

What it is not useful for: any claim of the form "AUra retrieves correctly
N% of the time". With nine answerable questions, one question is eleven
percentage points, and the corpus was written by the same person who wrote
the retriever. That is the definition of an unrepresentative benchmark.

Under `--fake-embeddings` (the default) the dense half is a deterministic hash
with no semantic content, so the dense and hybrid columns measure plumbing
only. Use `--real-embeddings` for anything you intend to interpret.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "apps" / "api"))
sys.path.insert(0, str(_ROOT))

from evaluation.metrics import ndcg_at_k, recall_at_k, reciprocal_rank  # noqa: E402
from evaluation.retrieval_modes import ranked_keys as _ranked_keys  # noqa: E402
from tests.fixtures.loader import load_synthetic_corpus  # noqa: E402
from tests.fixtures.synthetic_corpus import QUESTIONS  # noqa: E402

from app.core.config import Settings, get_settings  # noqa: E402
from app.db.session import dispose_engine, get_sessionmaker, init_engine  # noqa: E402
from app.services.retrieval.service import RetrievalService  # noqa: E402

# ASCII only: this is printed to a Windows console whose default code page
# renders an em dash as a replacement character, and a mangled disclaimer is
# a disclaimer people stop reading.
BANNER = "SYNTHETIC FIXTURE RESULTS - NOT AU BANK RETRIEVAL ACCURACY"


# The metric definitions and the three retrieval modes live in `evaluation/`,
# imported above. They were defined here first; the dataset runner needs the
# same ones, and two copies of a metric definition drift until two reports
# disagree about what Recall@5 means.


@dataclass
class Scores:
    """Aggregated metrics for one configuration."""

    label: str
    recall_at_5: float = 0.0
    recall_at_10: float = 0.0
    mrr: float = 0.0
    ndcg_at_5: float = 0.0
    ndcg_at_10: float = 0.0
    #: Over the unanswerable questions only. An abstention rate that mixed in
    #: answerable questions would reward a system that abstains on everything.
    abstention_rate: float = 0.0
    #: Abstentions on questions that *do* have an answer. A pure cost.
    false_abstention_rate: float = 0.0
    answerable_count: int = 0
    unanswerable_count: int = 0


# --------------------------------------------------------------------------- #
# Evaluation
# --------------------------------------------------------------------------- #


async def evaluate(
    service: RetrievalService,
    owner_id: uuid.UUID,
    key_of: dict[uuid.UUID, str],
    *,
    mode: str,
    top_k: int = 10,
    verbose: bool = False,
) -> Scores:
    answerable = [q for q in QUESTIONS if q.answerable]
    unanswerable = [q for q in QUESTIONS if not q.answerable]

    scores = Scores(
        label=mode,
        answerable_count=len(answerable),
        unanswerable_count=len(unanswerable),
    )

    for question in answerable:
        retrieved, abstained = await _ranked_keys(
            service, question.question, owner_id, key_of, mode=mode, top_k=top_k
        )
        relevant = set(question.relevant)

        scores.recall_at_5 += recall_at_k(retrieved, relevant, 5)
        scores.recall_at_10 += recall_at_k(retrieved, relevant, 10)
        scores.mrr += reciprocal_rank(retrieved, relevant)
        scores.ndcg_at_5 += ndcg_at_k(retrieved, relevant, 5)
        scores.ndcg_at_10 += ndcg_at_k(retrieved, relevant, 10)
        scores.false_abstention_rate += 1.0 if abstained else 0.0

        if verbose:
            hit = "HIT " if set(retrieved[:5]) & relevant else "MISS"
            tags = ",".join(question.tags)
            print(f"  [{hit}] ({tags}) {question.question}")
            print(f"         want {sorted(relevant)}")
            print(f"         got  {retrieved[:5]}")

    for question in unanswerable:
        _, abstained = await _ranked_keys(
            service, question.question, owner_id, key_of, mode=mode, top_k=top_k
        )
        scores.abstention_rate += 1.0 if abstained else 0.0
        if verbose:
            mark = "ABSTAIN" if abstained else "ANSWERED"
            print(f"  [{mark}] {question.question}")

    n = len(answerable) or 1
    scores.recall_at_5 /= n
    scores.recall_at_10 /= n
    scores.mrr /= n
    scores.ndcg_at_5 /= n
    scores.ndcg_at_10 /= n
    scores.false_abstention_rate /= n
    scores.abstention_rate /= len(unanswerable) or 1
    return scores


def print_table(results: list[Scores]) -> None:
    header = f"{'metric':<24}" + "".join(f"{r.label:>12}" for r in results)
    print(header)
    print("-" * len(header))
    rows = [
        ("Recall@5", "recall_at_5"),
        ("Recall@10", "recall_at_10"),
        ("MRR", "mrr"),
        ("nDCG@5", "ndcg_at_5"),
        ("nDCG@10", "ndcg_at_10"),
        ("Abstention (correct)", "abstention_rate"),
        ("Abstention (false)", "false_abstention_rate"),
    ]
    for label, attribute in rows:
        values = "".join(f"{getattr(r, attribute):>12.3f}" for r in results)
        print(f"{label:<24}{values}")


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


async def run(args: argparse.Namespace) -> int:
    settings: Settings = get_settings()

    updates: dict[str, object] = {}
    if args.real_embeddings:
        updates["embedding_provider"] = "bge_m3"
    if args.rerank:
        updates["reranker_provider"] = "cross_encoder"
    if updates:
        settings = settings.model_copy(update=updates)

    print()
    print("=" * 78)
    print(BANNER)
    print("=" * 78)
    print(f"Corpus:     synthetic fixtures ({len(QUESTIONS)} questions, fictional 'Testbank')")
    print(f"Embeddings: {settings.embedding_provider}")
    print(f"Reranker:   {settings.reranker_provider}")
    print(f"RRF k:      {settings.retrieval_rrf_k}")
    # Keyed on the resolved provider, not on the flag. The flag only *forces*
    # BGE-M3; the environment may already select it, and a warning that
    # contradicted the line above it would be worse than none.
    if settings.embedding_provider == "fake":
        print()
        print("WARNING: the fake embedding provider is in use. It is a deterministic")
        print("         hash with no semantic content, so the dense and hybrid")
        print("         columns below measure plumbing, not retrieval quality.")
        print("         Pass --real-embeddings for interpretable numbers.")
    print()

    init_engine(settings)
    results: list[Scores] = []
    try:
        async with get_sessionmaker()() as session:
            subject = f"eval_{uuid.uuid4().hex[:12]}"
            corpus = await load_synthetic_corpus(session, settings, subject=subject)
            await session.commit()

            service = RetrievalService(session, settings)
            try:
                for mode in args.modes:
                    if args.verbose:
                        print(f"--- {mode} ---")
                    results.append(
                        await evaluate(
                            service,
                            corpus.owner.id,
                            corpus.chunk_keys,
                            mode=mode,
                            top_k=args.top_k,
                            verbose=args.verbose,
                        )
                    )
                    if args.verbose:
                        print()
            finally:
                # The evaluation corpus is written to a real database. Remove
                # it, or repeated runs accumulate tenants full of fixture
                # content that could later be mistaken for ingested material.
                if not args.keep:
                    await session.delete(corpus.owner)
                    await session.commit()
    finally:
        await dispose_engine()

    print_table(results)
    print()
    print(f"Questions: {results[0].answerable_count} answerable, ")
    print(f"           {results[0].unanswerable_count} unanswerable (abstention is measured")
    print("           on these only; abstaining on an answerable question is")
    print("           counted separately as a false abstention).")
    print()
    print("CAVEAT: the corpus holds 11 chunks, fewer than top_k. Dense retrieval")
    print("        therefore returns essentially everything, so its Recall@10 is")
    print("        near-automatic and says little. MRR and nDCG, which depend on")
    print("        position rather than membership, are the figures worth reading")
    print("        here; recall becomes meaningful only on a corpus large enough")
    print("        for a retriever to miss something.")
    print()
    print("Thresholds are UNCALIBRATED structural defaults. Calibrating them")
    print("requires an authorised corpus and a question set written by someone")
    print("who knows the real documents. See docs/retrieval.md.")
    print()
    print(BANNER)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate retrieval against synthetic fixtures. NOT an AU Bank benchmark.",
    )
    parser.add_argument(
        "--modes",
        nargs="+",
        default=["keyword", "dense", "hybrid"],
        choices=["keyword", "dense", "hybrid"],
        help="Configurations to compare, side by side.",
    )
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument(
        "--real-embeddings",
        action="store_true",
        help="Use BGE-M3. Required for any number you intend to interpret.",
    )
    parser.add_argument(
        "--rerank",
        action="store_true",
        help="Enable cross-encoder reranking. Needs the weights downloaded.",
    )
    parser.add_argument("--verbose", action="store_true", help="Print per-question outcomes.")
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Leave the evaluation corpus in the database for inspection.",
    )
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
