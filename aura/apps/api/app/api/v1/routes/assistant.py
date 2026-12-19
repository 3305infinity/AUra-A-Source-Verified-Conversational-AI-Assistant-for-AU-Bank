"""The assistant workflow endpoint.

One authenticated route into the LangGraph orchestration layer. It does no
banking work itself: it validates, hands the request to `AssistantService`
with the authenticated tenant, and projects the result field by field.

As with `/answers`, every outcome is a 200. A refusal, a handoff and a request
for a missing interest rate are all honest responses to a well-formed request;
an HTTP error would claim the request was malformed, which it was not.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.routes.answers import _answer_to_read
from app.core.config import Settings
from app.core.logging import get_logger
from app.dependencies.auth import CurrentUser
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.schemas.assistant import (
    AssistantQuery,
    AssistantResponse,
    CalculationInputsRead,
    ComparisonCellRead,
    ComparisonRowRead,
    EmiRead,
    FdRead,
)
from app.schemas.retrieval import EvidenceAssessmentRead
from app.services.answers.credentials import redact_credentials
from app.services.assistant.service import (
    AssistantRequest,
    AssistantResult,
    AssistantService,
)
from app.services.assistant.state import CalculationInputs

logger = get_logger(__name__)
router = APIRouter(prefix="/assistant", tags=["assistant"])


def _inputs_to_read(inputs: CalculationInputs | None) -> CalculationInputsRead | None:
    if inputs is None:
        return None
    return CalculationInputsRead(
        principal=inputs.principal,
        annual_rate_percent=inputs.annual_rate_percent,
        tenure_months=inputs.tenure_months,
        compounding=inputs.compounding,
        inferred_fields=list(inputs.inferred_fields),
    )


def _result_to_response(question: str, result: AssistantResult) -> AssistantResponse:
    """Project the workflow result. Field by field, never `model_validate`.

    The same rule the retrieval and answer routes follow: an explicit
    projection cannot leak an internal field that someone adds to the service
    dataclass later.

    The echoed question is redacted on the way out. A message containing an
    OTP, PIN, CVV, card or account number is already stripped before it is
    stored and never reaches the logs, but it was still being handed back
    verbatim in this field -- so a credential survived in the response body,
    and anything that caches, proxies or screenshots that body kept it.
    Storage, logs and now the echo all use the same redactor.
    """
    redacted, _ = redact_credentials(question)
    return AssistantResponse(
        question=redacted,
        intent=result.intent,
        route_reason=result.route_reason,
        status=result.status,
        message=result.message,
        notes=list(result.notes),
        answer=_answer_to_read(result.answer) if result.answer is not None else None,
        emi=(
            EmiRead(
                principal=result.emi.principal,
                annual_rate_percent=result.emi.annual_rate_percent,
                tenure_months=result.emi.tenure_months,
                monthly_emi=result.emi.monthly_emi,
                total_payment=result.emi.total_payment,
                total_interest=result.emi.total_interest,
            )
            if result.emi is not None
            else None
        ),
        fd=(
            FdRead(
                principal=result.fd.principal,
                annual_rate_percent=result.fd.annual_rate_percent,
                tenure_months=result.fd.tenure_months,
                compounding=result.fd.compounding,
                maturity_amount=result.fd.maturity_amount,
                interest_earned=result.fd.interest_earned,
            )
            if result.fd is not None
            else None
        ),
        calculation_inputs=_inputs_to_read(result.resolved_inputs),
        products=list(result.products),
        comparison=[
            ComparisonRowRead(
                attribute=row.attribute,
                values=[
                    ComparisonCellRead(product=product, value=value)
                    for product, value in row.values
                ],
            )
            for row in result.comparison
        ],
        official_urls=list(result.official_urls),
        # Only when it differs from what was typed. Echoing an identical
        # string would make every single-turn answer look like it had been
        # reinterpreted.
        resolved_question=(
            result.resolved_question if result.resolved_question != question else None
        ),
        referents=list(result.referents),
        unresolved_reference=result.unresolved_reference,
    )


def _attach_assessment(response: AssistantResponse, result: AssistantResult) -> None:
    """Fill in `retrieval_assessment`, when the caller asked and there is one.

    Shared with the conversation route, which persists the response it builds:
    a reloaded thread has to render the same evidence diagnostics the user was
    shown, and it could not if only this endpoint produced them.

    A no-op when no retrieval ran — a handoff or a pure calculation has no
    evidence to assess, and an empty assessment would imply it did.
    """
    if result.retrieval is None:
        return

    assessment = result.retrieval.assessment
    response.retrieval_assessment = EvidenceAssessmentRead(
        strength=assessment.strength,
        should_abstain=assessment.should_abstain,
        reason=assessment.reason,
        explanation=assessment.explanation,
        result_count=assessment.result_count,
        strong_count=assessment.strong_count,
        best_dense_score=assessment.best_dense_score,
        best_rrf_score=assessment.best_rrf_score,
        citation_gaps=list(assessment.citation_gaps),
        thresholds_calibrated=assessment.thresholds_calibrated,
    )


@router.post(
    "/query",
    response_model=AssistantResponse,
    summary="Route a banking question through the workflow graph",
)
async def assistant_query(
    payload: AssistantQuery,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AssistantResponse:
    """Answer a banking question through the appropriate workflow.

    Routing is deterministic and runs before any retrieval, so an
    account-specific request is handed off without a document being fetched to
    answer it. Calculations are exact `Decimal` arithmetic, never generated.
    """
    service = AssistantService(session, settings)

    calculation = (
        CalculationInputs(
            principal=payload.calculation.principal,
            annual_rate_percent=payload.calculation.annual_rate_percent,
            tenure_months=payload.calculation.tenure_months,
            compounding=payload.calculation.compounding,
        )
        if payload.calculation is not None
        else None
    )

    result = await service.run(
        AssistantRequest(
            question=payload.question,
            language=payload.language,
            top_k=payload.top_k,
            calculation=calculation,
        ),
        # The only source of tenant identity. There is no such request field.
        owner_id=user.id,
    )

    response = _result_to_response(payload.question, result)

    if payload.include_assessment:
        _attach_assessment(response, result)

    return response
