"""Analytics response schemas.

Metric definitions live in `services/analytics.py` and are repeated in
`docs/analytics.md`. They are not restated here, because three copies of a
definition is two too many — but every field below carries the note a reader
needs in order not to misread it.

The recurring shape is **`None` rather than `0`** for "nothing to divide".
A dashboard that renders "0% of citations covered" when no claim was made is
reporting a catastrophe that did not happen, and an operator who learns to
ignore that panel will ignore it on the day it is real.
"""

from __future__ import annotations

from datetime import datetime

from app.schemas.common import AuraModel


class LatencyRead(AuraModel):
    """Percentiles over answers that were actually measured.

    `sample_size` is not decoration. Latencies were only recorded from the
    migration that added the column onward, and a p95 over a handful of
    answers is not a service level. The client renders the warning when
    `is_meaningful` is false rather than hiding the number, so the figure is
    visible and labelled instead of absent and assumed.
    """

    sample_size: int
    is_meaningful: bool
    p50_ms: int | None
    p95_ms: int | None
    p99_ms: int | None
    max_ms: int | None


class UsageRead(AuraModel):
    """Token usage and provider cost, or why there is none.

    Never estimated. The extractive provider calls no model, and Bedrock has
    never been invoked from this deployment — multiplying a guess by a public
    price list would produce something that looks like a measurement and is
    not one.
    """

    available: bool
    #: Specific to what actually ran, so an operator can tell "nothing calls a
    #: model" from "the thing that reports this was never invoked".
    reason: str
    total_input_tokens: int | None = None
    total_output_tokens: int | None = None
    estimated_cost_usd: float | None = None


class AnswerAnalyticsRead(AuraModel):
    """Aggregate over answers AUra actually produced and stored."""

    #: Start of the window. Always set; there is no unbounded option.
    since: datetime
    #: Assistant turns in the window. The matching user turns are not counted.
    total_questions: int

    #: Distribution over `AnswerState` as the user was shown it.
    by_state: dict[str, int]
    by_language: dict[str, int]
    by_intent: dict[str, int]
    by_provider: dict[str, int]

    #: Answers that ended `generation_failed`.
    provider_failures: int
    #: Answers that ended `insufficient_evidence`. Operationally a retrieval
    #: failure; **not** a defect count. Abstaining is correct behaviour, and
    #: on an empty corpus it is the only correct behaviour.
    retrieval_failures: int

    claims_total: int
    claims_with_citations: int
    #: `None` when no claims were produced in the window.
    citation_coverage: float | None

    latency: LatencyRead
    tokens: UsageRead
