"""Analytics endpoints.

Two routes with the same body and different scopes, which is deliberate:

* `GET /analytics/answers` — this tenant's own answers, scoped by `owner_id`
  in SQL.
* `GET /admin/analytics/answers` — across every tenant, admin only.

The admin variant crosses tenants for the same reason the source review queue
does: operational problems do not respect tenant lines. What makes it safe is
that **everything returned is a count or a percentile.** No question text, no
answer text, no conversation id and no user identity is in the response model,
so there is nothing here one tenant could learn about another.

The window is bounded and has no "all time" option. An unbounded aggregate
over a table that grows with every answer is the query that gets slower every
week, and Request W asks specifically for no expensive query on refresh.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.dependencies.auth import AdminUser, CurrentUser
from app.dependencies.db import get_db_session
from app.schemas.analytics import AnswerAnalyticsRead, LatencyRead, UsageRead
from app.services.analytics import (
    DEFAULT_WINDOW_DAYS,
    MAX_WINDOW_DAYS,
    AnalyticsService,
    AnswerAnalytics,
)

logger = get_logger(__name__)
router = APIRouter(tags=["analytics"])


def _to_read(data: AnswerAnalytics) -> AnswerAnalyticsRead:
    return AnswerAnalyticsRead(
        since=data.since,
        total_questions=data.total_questions,
        by_state=data.by_state,
        by_language=data.by_language,
        by_intent=data.by_intent,
        by_provider=data.by_provider,
        provider_failures=data.provider_failures,
        retrieval_failures=data.retrieval_failures,
        claims_total=data.claims_total,
        claims_with_citations=data.claims_with_citations,
        citation_coverage=data.citation_coverage,
        latency=LatencyRead(
            sample_size=data.latency.sample_size,
            is_meaningful=data.latency.is_meaningful,
            p50_ms=data.latency.p50_ms,
            p95_ms=data.latency.p95_ms,
            p99_ms=data.latency.p99_ms,
            max_ms=data.latency.max_ms,
        ),
        tokens=UsageRead(
            available=data.tokens.available,
            reason=data.tokens.reason,
            total_input_tokens=data.tokens.total_input_tokens,
            total_output_tokens=data.tokens.total_output_tokens,
            estimated_cost_usd=data.tokens.estimated_cost_usd,
        ),
    )


@router.get(
    "/analytics/answers",
    response_model=AnswerAnalyticsRead,
    summary="Aggregate metrics over your own answers",
)
async def my_answer_analytics(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    days: Annotated[int, Query(ge=1, le=MAX_WINDOW_DAYS)] = DEFAULT_WINDOW_DAYS,
) -> AnswerAnalyticsRead:
    service = AnalyticsService(session)
    return _to_read(await service.answers(owner_id=user.id, days=days))


@router.get(
    "/admin/analytics/answers",
    response_model=AnswerAnalyticsRead,
    summary="Aggregate metrics across tenants (admin)",
)
async def admin_answer_analytics(
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    days: Annotated[int, Query(ge=1, le=MAX_WINDOW_DAYS)] = DEFAULT_WINDOW_DAYS,
) -> AnswerAnalyticsRead:
    service = AnalyticsService(session)
    logger.info("admin_analytics_read", admin_user_id=str(admin.id), days=days)
    return _to_read(await service.answers(owner_id=None, days=days))
