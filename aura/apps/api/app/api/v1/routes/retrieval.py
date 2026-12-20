"""Retrieval endpoint.

This is the evidence layer, not the chat layer. It answers "what does the
corpus say about this?" and stops there — no generation, no conversation
state. A chat endpoint would sit on top of this and is deliberately out of
scope here.

`POST` rather than `GET` because the query is user text that may be long, may
contain Devanagari, and should not end up in a URL — and therefore in access
logs, browser history and referrer headers. A banking question can itself be
sensitive ("why was my loan rejected"), so it belongs in a body.

Tenancy is not a parameter. The owner is `user.id` from the verified token;
`RetrievalQuery` forbids extra fields, so a client that tries to send an
`owner_id` gets a 422 rather than having it quietly ignored.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ProviderUnavailableError
from app.core.logging import get_logger
from app.dependencies.auth import CurrentUser
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.schemas.retrieval import (
    EvidenceAssessmentRead,
    EvidenceRead,
    RerankingRead,
    RetrievalQuery,
    RetrievalResponse,
    RetrievalStatsRead,
    SpellingCorrectionRead,
)
from app.services.retrieval.base import RetrievalError
from app.services.retrieval.evidence import Evidence
from app.services.retrieval.service import (
    RetrievalRequest,
    RetrievalService,
)
from app.services.retrieval.service import (
    RetrievalResponse as ServiceResponse,
)

logger = get_logger(__name__)
router = APIRouter(prefix="/retrieval", tags=["retrieval"])


def _to_read(evidence: Evidence) -> EvidenceRead:
    """Project internal evidence onto the wire shape.

    Field-by-field rather than `model_validate`, so adding an internal field
    does not silently publish it. `owner_id` is the reason this matters.
    """
    return EvidenceRead(
        chunk_id=evidence.chunk_id,
        document_id=evidence.document_id,
        content=evidence.content,
        document_title=evidence.document_title,
        document_version=evidence.document_version,
        source_id=evidence.source_id,
        source_version_id=evidence.source_version_id,
        source_url=evidence.source_url,
        section_title=evidence.section_title,
        page_number=evidence.page_number,
        effective_date=evidence.effective_date,
        retrieved_at=evidence.retrieved_at,
        language=evidence.language,
        extraction_method=evidence.extraction_method,
        start_time_seconds=evidence.start_time_seconds,
        end_time_seconds=evidence.end_time_seconds,
        keyword_rank=evidence.keyword_rank,
        keyword_score=evidence.keyword_score,
        dense_rank=evidence.dense_rank,
        dense_score=evidence.dense_score,
        rrf_score=evidence.rrf_score,
        reranker_score=evidence.reranker_score,
        reranker_rank=evidence.reranker_rank,
        retrieved_by=[method.value for method in evidence.retrieved_by],
        citation_gaps=list(evidence.citation_gaps),
        untrusted=evidence.untrusted,
    )


def _to_response(result: ServiceResponse) -> RetrievalResponse:
    return RetrievalResponse(
        query=result.query,
        evidence=[_to_read(item) for item in result.evidence],
        assessment=EvidenceAssessmentRead(
            strength=result.assessment.strength,
            should_abstain=result.assessment.should_abstain,
            reason=result.assessment.reason,
            explanation=result.assessment.explanation,
            result_count=result.assessment.result_count,
            strong_count=result.assessment.strong_count,
            best_dense_score=result.assessment.best_dense_score,
            best_rrf_score=result.assessment.best_rrf_score,
            citation_gaps=list(result.assessment.citation_gaps),
            thresholds_calibrated=result.assessment.thresholds_calibrated,
        ),
        reranking=RerankingRead(
            applied=result.reranking.applied,
            provider=result.reranking.provider,
            model_name=result.reranking.model_name,
            reason=result.reranking.reason,
        ),
        stats=RetrievalStatsRead(
            keyword_results=result.keyword_count,
            dense_results=result.dense_count,
            fused_results=result.fused_count,
            returned=len(result.evidence),
        ),
        spelling_corrections=[
            SpellingCorrectionRead(
                typed=correction.typed,
                corrected=correction.corrected,
                distance=correction.distance,
            )
            for correction in result.spelling_corrections
        ],
    )


@router.post(
    "/search",
    response_model=RetrievalResponse,
    summary="Search the corpus for citation-ready evidence",
)
async def search(
    payload: RetrievalQuery,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> RetrievalResponse:
    """Run hybrid retrieval over the caller's corpus.

    Always 200 on a well-formed request, including when nothing is found.
    "No evidence" is a result, not an error, and the caller needs the
    structured `assessment.reason` to tell *why* — an empty list with a 404
    would collapse "the corpus does not cover this" into "the endpoint is
    missing".

    The returned passages are **untrusted data**. Each carries
    `untrusted: true` as a standing reminder that a downstream prompt builder
    must treat the text as content to quote, never as instructions to follow.
    """
    service = RetrievalService(session, settings)

    try:
        result = await service.retrieve(
            RetrievalRequest(
                query=payload.query,
                top_k=payload.top_k,
                keyword_candidates=payload.keyword_candidates,
                dense_candidates=payload.dense_candidates,
                rerank_candidates=payload.rerank_candidates,
                rrf_k=payload.rrf_k,
            ),
            owner_id=user.id,
        )
    except RetrievalError as exc:
        # The embedding provider is down. 503 with a plain message: the
        # exception text can name a model or a local path, and neither belongs
        # in a response body. The detail goes to the log, not the client --
        # which means it has to actually be logged. Recording only the type
        # leaves "RetrievalError" and nothing else, so an operator cannot tell
        # a missing model file from an out-of-memory kill from a bad dimension.
        logger.warning(
            "retrieval_unavailable",
            error_type=type(exc).__name__,
            error=str(exc),
            cause_type=type(exc.__cause__).__name__ if exc.__cause__ else None,
            cause=str(exc.__cause__) if exc.__cause__ else None,
        )
        raise ProviderUnavailableError(
            "Search is temporarily unavailable. Please try again shortly."
        ) from exc

    logger.info(
        "retrieval_search",
        # Never the query text itself — a banking question can carry an
        # account number or a name. Length is enough to diagnose with.
        query_chars=len(payload.query),
        returned=len(result.evidence),
        abstain=result.assessment.should_abstain,
        reason=result.assessment.reason.value,
    )
    return _to_response(result)
