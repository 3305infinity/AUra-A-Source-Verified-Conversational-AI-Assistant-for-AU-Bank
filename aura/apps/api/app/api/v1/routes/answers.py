"""Answer-generation endpoint.

Sits on top of the retrieval endpoint's pipeline rather than beside it: this
route invokes `RetrievalService` through `AnswerService` and never accepts
evidence from a client. A caller cannot nominate which passages to answer
from, which is what keeps tenant, approval and version filtering meaningful —
they are enforced in SQL during retrieval, and there is no second path in.

Every outcome is a 200, including refusals. `OUT_OF_SCOPE`,
`INSUFFICIENT_EVIDENCE` and `GENERATION_FAILED` are answers in the sense that
matters: the caller asked a question and this is the honest response to it.
An HTTP error would say the request was malformed, which it was not.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.routes.retrieval import _to_read as _evidence_to_read
from app.core.config import Settings
from app.core.errors import ProviderUnavailableError
from app.core.logging import get_logger
from app.dependencies.auth import CurrentUser
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.schemas.answer import (
    AnswerQuery,
    AnswerRead,
    AnswerResponse,
    CitationRead,
    ClaimRead,
    ConflictRead,
)
from app.schemas.retrieval import EvidenceAssessmentRead
from app.services.answers.base import Citation, Claim, ConflictReport, GeneratedAnswer
from app.services.answers.service import AnswerRequest, AnswerService
from app.services.retrieval.base import RetrievalError

logger = get_logger(__name__)
router = APIRouter(prefix="/answers", tags=["answers"])


def _citation_to_read(citation: Citation) -> CitationRead:
    return CitationRead(
        chunk_id=citation.chunk_id,
        document_id=citation.document_id,
        document_title=citation.document_title,
        document_filename=citation.document_filename,
        document_version=citation.document_version,
        source_id=citation.source_id,
        source_version_id=citation.source_version_id,
        source_url=citation.source_url,
        section_title=citation.section_title,
        page_number=citation.page_number,
        effective_date=citation.effective_date,
        retrieved_at=citation.retrieved_at,
        indexed_at=citation.indexed_at,
        missing_fields=list(citation.missing_fields),
    )


def _claim_to_read(claim: Claim) -> ClaimRead:
    return ClaimRead(
        text=claim.text,
        citations=[_citation_to_read(c) for c in claim.citations],
        aspect=claim.aspect,
        verbatim=claim.verbatim,
        continues_in_source=claim.continues_in_source,
        continues_from_source=claim.continues_from_source,
        facts=[fact.raw for fact in claim.facts],
    )


def _conflict_to_read(conflict: ConflictReport) -> ConflictRead:
    return ConflictRead(
        subject=conflict.subject,
        kind=conflict.kind,
        explanation=conflict.explanation,
        claims=[_claim_to_read(c) for c in conflict.claims],
        date_separated=conflict.date_separated,
    )


def _answer_to_read(answer: GeneratedAnswer) -> AnswerRead:
    return AnswerRead(
        state=answer.state,
        text=answer.text,
        claims=[_claim_to_read(c) for c in answer.claims],
        language=answer.language,
        provider=answer.provider,
        model_name=answer.model_name,
        conflicts=[_conflict_to_read(c) for c in answer.conflicts],
        unanswered_aspects=list(answer.unanswered_aspects),
        limitations=list(answer.limitations),
        rejected_claim_count=answer.rejected_claim_count,
    )


@router.post(
    "",
    response_model=AnswerResponse,
    summary="Answer a question from the caller's corpus",
)
async def generate_answer(
    payload: AnswerQuery,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AnswerResponse:
    """Answer a banking question using only retrieved, approved evidence.

    Returns 200 for every outcome, with `answer.state` carrying what actually
    happened. Each claim carries its own citations so a frontend can render
    them inline.

    No claim survives that asserts a number absent from its cited evidence,
    whatever the provider proposed.
    """
    service = AnswerService(session, settings)

    try:
        result = await service.answer(
            AnswerRequest(
                question=payload.question,
                language=payload.language,
                top_k=payload.top_k,
            ),
            owner_id=user.id,
        )
    except RetrievalError as exc:
        # Retrieval's embedding provider is down. Generic message to the
        # client: the exception text can name a model or a local path. The
        # full detail belongs in the log, where it is the only thing that makes
        # the outage diagnosable.
        logger.warning(
            "answer_retrieval_unavailable",
            error_type=type(exc).__name__,
            error=str(exc),
            cause_type=type(exc.__cause__).__name__ if exc.__cause__ else None,
            cause=str(exc.__cause__) if exc.__cause__ else None,
        )
        raise ProviderUnavailableError(
            "Search is temporarily unavailable. Please try again shortly."
        ) from exc

    logger.info(
        "answer_generated",
        # Never the question or the answer text — both are redacted keys, and
        # a banking question can carry an account number.
        question_chars=len(payload.question),
        state=result.answer.state.value,
        claims=len(result.answer.claims),
        conflicts=len(result.answer.conflicts),
        rejected=result.answer.rejected_claim_count,
        provider=result.answer.provider,
        language=result.answer.language.value,
    )

    return AnswerResponse(
        question=result.retrieval.query,
        answer=_answer_to_read(result.answer),
        retrieval_assessment=EvidenceAssessmentRead(
            strength=result.retrieval.assessment.strength,
            should_abstain=result.retrieval.assessment.should_abstain,
            reason=result.retrieval.assessment.reason,
            explanation=result.retrieval.assessment.explanation,
            result_count=result.retrieval.assessment.result_count,
            strong_count=result.retrieval.assessment.strong_count,
            best_dense_score=result.retrieval.assessment.best_dense_score,
            best_rrf_score=result.retrieval.assessment.best_rrf_score,
            citation_gaps=list(result.retrieval.assessment.citation_gaps),
            thresholds_calibrated=result.retrieval.assessment.thresholds_calibrated,
        ),
        evidence=(
            [_evidence_to_read(item) for item in result.retrieval.evidence]
            if payload.include_evidence
            else None
        ),
    )
