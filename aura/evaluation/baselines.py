"""Retrieval baseline comparison over the evaluation dataset.

Same questions, same corpora, same ground truth, three retrieval
configurations. The *ordering* of these results carries over to a real corpus
much better than the absolute values do, which is the only reason a synthetic
comparison is worth running at all.

Under the fake embedding provider the dense column is a deterministic hash
with no semantic content. It is still reported — suppressing it would hide
that the default configuration cannot do semantic retrieval — but the report
labels it, and any dense or hybrid figure from such a run measures plumbing
rather than quality.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from tests.fixtures.loader import load_synthetic_corpus

from app.core.config import Settings
from app.services.retrieval.service import RetrievalService
from evaluation.corpora import NO_CORPUS, corpus_named
from evaluation.metrics import ndcg_at_k, recall_at_k, reciprocal_rank
from evaluation.retrieval_modes import MODES, ranked_keys
from evaluation.schema import Dataset, Example

__all__ = ["BaselineScores", "render_baselines", "run_baselines"]


@dataclass
class BaselineScores:
    mode: str
    recall_at_5: float = 0.0
    recall_at_10: float = 0.0
    mrr: float = 0.0
    ndcg_at_5: float = 0.0
    ndcg_at_10: float = 0.0
    #: Abstention measured only over examples with no relevant passage. Mixing
    #: in answerable questions would reward a retriever that finds nothing.
    correct_abstention: float = 0.0
    false_abstention: float = 0.0
    scored: int = 0
    unanswerable: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "recall_at_5": self.recall_at_5,
            "recall_at_10": self.recall_at_10,
            "mrr": self.mrr,
            "ndcg_at_5": self.ndcg_at_5,
            "ndcg_at_10": self.ndcg_at_10,
            "correct_abstention": self.correct_abstention,
            "false_abstention": self.false_abstention,
            "scored": self.scored,
            "unanswerable": self.unanswerable,
        }


@dataclass
class _Accumulator:
    totals: dict[str, float] = field(default_factory=dict)

    def add(self, name: str, value: float) -> None:
        self.totals[name] = self.totals.get(name, 0.0) + value


async def run_baselines(
    sessionmaker: Any,
    settings: Settings,
    dataset: Dataset,
    *,
    top_k: int = 10,
) -> list[BaselineScores]:
    """Score every retrieval mode over the dataset's answerable examples.

    Examples with no corpus are skipped: there is nothing to retrieve, so
    including them would report an abstention rate of 1.000 for every mode and
    tell a reader nothing about any of them.
    """
    scored: list[Example] = [e for e in dataset if e.corpus != NO_CORPUS]
    by_corpus: dict[str, list[Example]] = {}
    for example in scored:
        by_corpus.setdefault(example.corpus, []).append(example)

    accumulators = {mode: _Accumulator() for mode in MODES}
    counts = {"scored": 0, "unanswerable": 0}

    for corpus_name, examples in sorted(by_corpus.items()):
        async with sessionmaker() as session:
            try:
                loaded = await load_synthetic_corpus(
                    session,
                    settings,
                    subject=f"eval_{uuid.uuid4().hex[:12]}",
                    documents=corpus_named(corpus_name),
                )
                await session.flush()
                service = RetrievalService(session, settings)

                for example in examples:
                    has_truth = bool(example.relevant_chunks)
                    if has_truth:
                        counts["scored"] += 1
                    else:
                        counts["unanswerable"] += 1

                    for mode in MODES:
                        retrieved, abstained = await ranked_keys(
                            service,
                            example.question,
                            loaded.owner.id,
                            loaded.chunk_keys,
                            mode=mode,
                            top_k=top_k,
                        )
                        accumulator = accumulators[mode]
                        if has_truth:
                            relevant = set(example.relevant_chunks)
                            accumulator.add("recall_at_5", recall_at_k(retrieved, relevant, 5))
                            accumulator.add("recall_at_10", recall_at_k(retrieved, relevant, 10))
                            accumulator.add("mrr", reciprocal_rank(retrieved, relevant))
                            accumulator.add("ndcg_at_5", ndcg_at_k(retrieved, relevant, 5))
                            accumulator.add("ndcg_at_10", ndcg_at_k(retrieved, relevant, 10))
                            accumulator.add("false_abstention", 1.0 if abstained else 0.0)
                        else:
                            accumulator.add("correct_abstention", 1.0 if abstained else 0.0)
            finally:
                await session.rollback()

    answerable = counts["scored"] or 1
    unanswerable = counts["unanswerable"] or 1
    results = []
    for mode in MODES:
        totals = accumulators[mode].totals
        results.append(
            BaselineScores(
                mode=mode,
                recall_at_5=totals.get("recall_at_5", 0.0) / answerable,
                recall_at_10=totals.get("recall_at_10", 0.0) / answerable,
                mrr=totals.get("mrr", 0.0) / answerable,
                ndcg_at_5=totals.get("ndcg_at_5", 0.0) / answerable,
                ndcg_at_10=totals.get("ndcg_at_10", 0.0) / answerable,
                correct_abstention=totals.get("correct_abstention", 0.0) / unanswerable,
                false_abstention=totals.get("false_abstention", 0.0) / answerable,
                scored=counts["scored"],
                unanswerable=counts["unanswerable"],
            )
        )
    return results


def render_baselines(results: list[BaselineScores], *, embedding_provider: str) -> str:
    lines = [
        "",
        "--- retrieval baselines ---",
        "",
        f"    {'metric':<24}" + "".join(f"{r.mode:>12}" for r in results),
        "    " + "-" * (24 + 12 * len(results)),
    ]
    rows = [
        ("Recall@5", "recall_at_5"),
        ("Recall@10", "recall_at_10"),
        ("MRR", "mrr"),
        ("nDCG@5", "ndcg_at_5"),
        ("nDCG@10", "ndcg_at_10"),
        ("Abstention (correct)", "correct_abstention"),
        ("Abstention (false)", "false_abstention"),
    ]
    for label, attribute in rows:
        values = "".join(f"{getattr(r, attribute):>12.3f}" for r in results)
        lines.append(f"    {label:<24}{values}")

    scored = results[0].scored if results else 0
    unanswerable = results[0].unanswerable if results else 0
    lines += [
        "",
        f"    {scored} examples with known relevant passages, " f"{unanswerable} with none.",
    ]
    if embedding_provider == "fake":
        lines += [
            "",
            "    WARNING: the fake embedding provider is in use. The dense column",
            "    is a deterministic hash with no semantic content, so dense and",
            "    hybrid here measure plumbing, not retrieval quality. Re-run with",
            "    --real-embeddings for figures worth interpreting.",
        ]
    return "\n".join(lines)
