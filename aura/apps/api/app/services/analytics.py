"""Aggregate metrics over answers AUra has actually produced.

Everything here is computed from `conversation_messages` — real persisted
turns, not a simulation and not a counter that resets on deploy. If the
dashboard says 14 answers, 14 answers are in the database.

Metric definitions
------------------
Stated here rather than in the UI, because a metric whose definition lives
only in a chart legend gets reinterpreted by whoever reads it next.

* **total_questions** — assistant turns in the window. One per answered
  submission. A user turn is not counted: the question and its answer are two
  rows and counting both would double everything.
* **by_state** — the `AnswerState` the answer layer reached: `answered`,
  `partial`, `insufficient_evidence`, `conflicting_evidence`, `out_of_scope`,
  `generation_failed`. Read from the stored payload, so it is the state the
  user was actually shown.
* **retrieval_failures** — answers that reached `insufficient_evidence`. Named
  as retrieval failures because that is what they are operationally: the
  corpus did not contain, or retrieval did not surface, what was asked for.
  **Not** a defect count — abstaining is correct behaviour, and on an empty
  corpus it is the only correct behaviour.
* **citation_coverage** — claims carrying at least one citation, divided by
  all claims, across the window. `None` when no claims were produced, because
  0.0 would read as "nothing is cited" rather than "nothing was claimed".
* **by_language** / **by_intent** — distribution over the stored answer
  language and the workflow that ran.
* **by_provider** — which answer provider produced each answer, and how many
  of those failed.
* **latency_ms** — percentiles over `conversation_messages.latency_ms`,
  reported with `sample_size` because a p95 over four answers is not a
  service level and must not be read as one. Rows stored before the column
  existed are excluded rather than treated as zero.
* **tokens / cost** — see below.

Token usage and provider cost
-----------------------------
Both are reported as **unavailable, with a reason**, and neither is estimated.

The extractive provider does not call a model: it selects sentences from
retrieved evidence, so there is no token count to report and no cost to
estimate. Bedrock would report `usage` on a Converse response, but **no
Bedrock invocation has ever been made from this repository** — there are no
AWS credentials and no configured model id.

Multiplying a token guess by a public price list would produce a number that
looks like a measurement and is not one. Request W says not to invent these
for providers that do not expose them, so the field carries `available: false`
and the reason, and the dashboard renders that rather than a zero.

Tenancy
-------
Every query takes `owner_id` and applies it as a WHERE predicate. The
admin-scoped variant passes `None` deliberately, and is safe for the same
reason the feedback aggregate is: **it returns only counts and percentiles.**
No question text, no answer text, no conversation id and no user identity
leaves this module.

Cost of the queries
-------------------
Each metric is one grouped aggregate over an indexed
`(owner_id, created_at)` range, not a row scan into Python. The window is
always bounded — there is no "all time" option — because an unbounded
aggregate over a table that grows with every answer is the query that gets
slower every week.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, cast, column, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ConversationMessage, MessageRole

__all__ = [
    "AnalyticsService",
    "AnswerAnalytics",
    "LatencySummary",
    "UsageAvailability",
]

#: Widest window any caller may request. Bounded for the reason in the module
#: docstring; the default is deliberately much smaller.
MAX_WINDOW_DAYS = 365
DEFAULT_WINDOW_DAYS = 30

#: Below this many measurements a percentile is reported but should not be
#: read as a service level. The dashboard renders the warning; the threshold
#: lives here so both agree.
MIN_MEANINGFUL_SAMPLE = 20

#: Used wherever a stored payload is expected to hold an array and might not.
_EMPTY_ARRAY = cast(literal("[]"), JSONB)


def _as_array(value):  # type: ignore[no-untyped-def]
    """`value` if it really is a JSON array, otherwise an empty array.

    `jsonb_array_elements` does not tolerate being handed an object or a
    scalar — it raises `cannot extract elements from a scalar`, which would
    take down the whole dashboard because one stored payload had a shape the
    answer layer no longer produces. Analytics must degrade to "nothing to
    count here", never to a 500.
    """
    return case((func.jsonb_typeof(value) == "array", value), else_=_EMPTY_ARRAY)


def _array_length(value):  # type: ignore[no-untyped-def]
    """Length of a JSON array, counting anything that is not one as zero.

    Same trap as above: `jsonb_array_length` returns NULL for a NULL input but
    *raises* for a non-array one, so `coalesce` alone does not make it safe.
    """
    return case((func.jsonb_typeof(value) == "array", func.jsonb_array_length(value)), else_=0)


@dataclass(frozen=True, slots=True)
class LatencySummary:
    sample_size: int
    p50_ms: int | None
    p95_ms: int | None
    p99_ms: int | None
    max_ms: int | None

    @property
    def is_meaningful(self) -> bool:
        """Whether the sample is large enough to quote."""
        return self.sample_size >= MIN_MEANINGFUL_SAMPLE


@dataclass(frozen=True, slots=True)
class UsageAvailability:
    """Token or cost measurement, or an honest account of why there is none."""

    available: bool
    reason: str
    total_input_tokens: int | None = None
    total_output_tokens: int | None = None
    estimated_cost_usd: float | None = None


@dataclass(frozen=True, slots=True)
class AnswerAnalytics:
    since: datetime
    total_questions: int
    by_state: dict[str, int] = field(default_factory=dict)
    by_language: dict[str, int] = field(default_factory=dict)
    by_intent: dict[str, int] = field(default_factory=dict)
    by_provider: dict[str, int] = field(default_factory=dict)
    provider_failures: int = 0
    retrieval_failures: int = 0
    claims_total: int = 0
    claims_with_citations: int = 0
    latency: LatencySummary = field(
        default_factory=lambda: LatencySummary(0, None, None, None, None)
    )
    tokens: UsageAvailability = field(
        default_factory=lambda: UsageAvailability(False, "not measured")
    )

    @property
    def citation_coverage(self) -> float | None:
        """`None`, not 0.0, when nothing was claimed. See the module docstring."""
        if not self.claims_total:
            return None
        return self.claims_with_citations / self.claims_total


class AnalyticsService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def answers(
        self,
        *,
        owner_id: uuid.UUID | None,
        days: int = DEFAULT_WINDOW_DAYS,
    ) -> AnswerAnalytics:
        """Aggregate persisted answers. `owner_id=None` crosses tenants (admin)."""
        days = max(1, min(days, MAX_WINDOW_DAYS))
        since = datetime.now(UTC) - timedelta(days=days)

        def _scoped(stmt):  # type: ignore[no-untyped-def]
            stmt = stmt.where(
                ConversationMessage.role == MessageRole.ASSISTANT,
                ConversationMessage.created_at >= since,
            )
            if owner_id is not None:
                stmt = stmt.where(ConversationMessage.owner_id == owner_id)
            return stmt

        total = int(
            (
                await self._session.execute(
                    _scoped(select(func.count()).select_from(ConversationMessage))
                )
            ).scalar_one()
        )

        # `status` and `intent` are plain columns on the message, so these are
        # grouped aggregates rather than JSON extraction.
        by_intent = await self._group(_scoped, ConversationMessage.intent)

        # State, language and provider live inside the stored payload. JSONB
        # path extraction keeps the grouping in PostgreSQL instead of pulling
        # every payload into Python to count it.
        answer = ConversationMessage.payload["answer"]
        by_state = await self._group(_scoped, answer["state"].astext)
        by_language = await self._group(_scoped, answer["language"].astext)
        by_provider = await self._group(_scoped, answer["provider"].astext)

        # Claim and citation totals. `_array_length` treats a missing or
        # malformed `claims` as zero, so one payload of an older shape cannot
        # take out the sum — or the request.
        claims_total = int(
            (
                await self._session.execute(
                    _scoped(
                        select(
                            func.coalesce(func.sum(_array_length(answer["claims"])), 0)
                        ).select_from(ConversationMessage)
                    )
                )
            ).scalar_one()
        )

        claims_with_citations = await self._claims_with_citations(_scoped)

        latency = await self._latency(_scoped)

        provider_failures = int(
            (
                await self._session.execute(
                    _scoped(
                        select(func.count())
                        .select_from(ConversationMessage)
                        .where(answer["state"].astext == "generation_failed")
                    )
                )
            ).scalar_one()
        )
        retrieval_failures = int(
            (
                await self._session.execute(
                    _scoped(
                        select(func.count())
                        .select_from(ConversationMessage)
                        .where(answer["state"].astext == "insufficient_evidence")
                    )
                )
            ).scalar_one()
        )

        return AnswerAnalytics(
            since=since,
            total_questions=total,
            by_state=by_state,
            by_language=by_language,
            by_intent=by_intent,
            by_provider=by_provider,
            provider_failures=provider_failures,
            retrieval_failures=retrieval_failures,
            claims_total=claims_total,
            claims_with_citations=claims_with_citations,
            latency=latency,
            tokens=_token_availability(by_provider),
        )

    async def _group(self, scoped, column) -> dict[str, int]:  # type: ignore[no-untyped-def]
        stmt = scoped(
            select(column, func.count()).select_from(ConversationMessage).group_by(column)
        )
        rows = (await self._session.execute(stmt)).all()
        return {str(key): int(count) for key, count in rows if key is not None}

    async def _claims_with_citations(self, scoped) -> int:  # type: ignore[no-untyped-def]
        """Claims carrying at least one citation.

        Needs an unnest of the claims array, because a claim-level property
        cannot be read from an answer-level aggregate. Written as a correlated
        scalar subquery — count the cited claims within each message, then sum
        those counts — so the work stays in PostgreSQL and one row of the
        outer query stays one message.

        A join against the unnest would be the shorter spelling and the wrong
        one: it multiplies the outer row by its claims, so any other aggregate
        selected alongside it would silently count each message once per claim.
        The unnested column is typed `JSONB` explicitly; left untyped,
        `value["citations"]` is not an indexable expression at all.
        """
        answer = ConversationMessage.payload["answer"]
        claim = (
            func.jsonb_array_elements(_as_array(answer["claims"]))
            .table_valued(column("value", JSONB))
            .alias("claim")
        )

        cited_in_this_message = (
            select(func.count())
            .select_from(claim)
            .where(_array_length(claim.c.value["citations"]) > 0)
            .correlate(ConversationMessage)
            .scalar_subquery()
        )

        stmt = scoped(
            select(func.coalesce(func.sum(cited_in_this_message), 0)).select_from(
                ConversationMessage
            )
        )
        result = (await self._session.execute(stmt)).scalar_one()
        return int(result or 0)

    async def _latency(self, scoped) -> LatencySummary:  # type: ignore[no-untyped-def]
        """Percentiles over recorded latencies.

        `percentile_disc` rather than `percentile_cont`: a discrete percentile
        returns a latency that an actual request had, which is the honest
        thing to put next to "p95". A continuous one interpolates between two
        requests and reports a duration nobody experienced.

        Rows with a NULL latency — every answer stored before the column
        existed — are excluded by the predicate rather than counted as zero,
        and `sample_size` reports how many were actually measured.
        """
        column = ConversationMessage.latency_ms
        stmt = scoped(
            select(
                func.count(column),
                func.percentile_disc(0.50).within_group(column.asc()),
                func.percentile_disc(0.95).within_group(column.asc()),
                func.percentile_disc(0.99).within_group(column.asc()),
                func.max(column),
            )
            .select_from(ConversationMessage)
            .where(column.is_not(None))
        )
        count, p50, p95, p99, largest = (await self._session.execute(stmt)).one()
        return LatencySummary(
            sample_size=int(count or 0),
            p50_ms=int(p50) if p50 is not None else None,
            p95_ms=int(p95) if p95 is not None else None,
            p99_ms=int(p99) if p99 is not None else None,
            max_ms=int(largest) if largest is not None else None,
        )


def _token_availability(by_provider: dict[str, int]) -> UsageAvailability:
    """Why there is no token count, specific to what actually ran.

    Deliberately not a single generic "unavailable": an operator who sees
    this needs to know whether the number is missing because nothing calls a
    model, or because the thing that would report it was never invoked.
    """
    providers = set(by_provider)

    if not providers:
        return UsageAvailability(False, "No answers in this window.")

    if providers <= {"extractive", "disabled", "mock"}:
        return UsageAvailability(
            False,
            "The configured answer provider does not call a model, so there "
            "are no tokens to count and no provider cost to report.",
        )

    return UsageAvailability(
        False,
        "Token usage is reported by the Bedrock Converse API, which has never "
        "been invoked from this deployment. No usage has been recorded, and "
        "none is estimated.",
    )
