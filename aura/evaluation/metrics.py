"""Ranking and proportion metrics, defined once.

These were previously spelled out inside `scripts/evaluate_retrieval.py`. They
live here now because the dataset runner needs the same definitions, and two
copies of a metric definition drift — at which point two reports disagree and
nobody can say which one moved.

Every function here is pure and deterministic. Nothing in this module touches
a database, a model or a network.
"""

from __future__ import annotations

import math

__all__ = [
    "ndcg_at_k",
    "recall_at_k",
    "reciprocal_rank",
    "wilson_interval",
]


def recall_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    """Fraction of the relevant passages that appear in the top k.

    Denominator is the number of relevant passages, not k. With two relevant
    passages and one found, this is 0.5 — not 0.2 for having filled one of
    five slots.
    """
    if not relevant:
        return 0.0
    return len(set(retrieved[:k]) & relevant) / len(relevant)


def reciprocal_rank(retrieved: list[str], relevant: set[str]) -> float:
    """1 / rank of the first relevant passage, 0 if none appears.

    Rewards putting a correct answer first rather than merely somewhere in the
    list — which is what matters when the output feeds a generator that reads
    the top few passages.
    """
    for position, key in enumerate(retrieved, start=1):
        if key in relevant:
            return 1.0 / position
    return 0.0


def ndcg_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    """Normalised discounted cumulative gain.

    Binary relevance: a passage either answers the question or does not. The
    discount is logarithmic, so position 1 is worth more than position 5 but
    not infinitely more.
    """
    if not relevant:
        return 0.0

    dcg = sum(
        1.0 / math.log2(position + 1)
        for position, key in enumerate(retrieved[:k], start=1)
        if key in relevant
    )
    ideal = sum(1.0 / math.log2(position + 1) for position in range(1, min(len(relevant), k) + 1))
    return dcg / ideal if ideal else 0.0


def wilson_interval(successes: int, trials: int, z: float = 1.96) -> tuple[float, float]:
    """95% confidence interval for a proportion, Wilson score.

    Wilson rather than the normal approximation because this dataset is small
    and its rates sit near 1.0 — exactly where the normal interval produces
    nonsense like 0.94 to 1.06, and where "18/18, so 100%" invites a reader to
    believe the next question will be answered correctly too.

    With 18 successes out of 18 this returns roughly (0.82, 1.00): still
    excellent, and honest that the true rate could be one in six wrong. That
    gap is the entire reason the interval is printed next to every proportion
    in the report.
    """
    if trials <= 0:
        return (0.0, 1.0)

    phat = successes / trials
    denominator = 1 + z**2 / trials
    centre = (phat + z**2 / (2 * trials)) / denominator
    margin = (z * math.sqrt(phat * (1 - phat) / trials + z**2 / (4 * trials**2))) / denominator
    return (max(0.0, centre - margin), min(1.0, centre + margin))
