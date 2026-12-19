"""Assistant workflow request and response schemas.

Same contract as retrieval and answers, for the same reasons: there is no
`owner_id` and no way to supply evidence, and `extra="forbid"` turns an
attempt at either into a 422 rather than a silently ignored field. The tenant
is the authenticated caller; the evidence comes from running retrieval
server-side.

The response is shaped so a caller can render a workflow result without
knowing which workflow ran: `status` says what happened, `message` is the
prose, and the workflow-specific payloads (`emi`, `fd`, `comparison`,
`official_urls`) are null unless that workflow produced them. `notes` carries
the assumptions and caveats, and is deliberately not optional — a figure
rendered without them is a figure presented as more certain than it is.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from pydantic import Field

from app.schemas.answer import AnswerRead
from app.schemas.common import AuraModel
from app.schemas.retrieval import EvidenceAssessmentRead
from app.services.answers.base import Language
from app.services.assistant.calculators.fd import CompoundingFrequency
from app.services.assistant.intent import Intent
from app.services.assistant.state import AssistantStatus


class CalculationInputsRead(AuraModel):
    """Numbers a calculator used, including which were read from the text."""

    principal: Decimal | None
    annual_rate_percent: Decimal | None
    tenure_months: int | None
    compounding: CompoundingFrequency | None
    #: Fields parsed out of the question rather than supplied explicitly, so a
    #: misparse is visible before anyone acts on the figure.
    inferred_fields: list[str]


class CalculationInputsWrite(AuraModel):
    """Explicit calculator inputs.

    All optional: a free-text question may carry them instead. Anything still
    missing is asked for, never assumed — in particular there is no default
    interest rate, because AUra does not know AU Bank's rates.
    """

    principal: Annotated[Decimal | None, Field(gt=0, le=Decimal("1000000000"))] = None
    annual_rate_percent: Annotated[Decimal | None, Field(ge=0, le=100)] = None
    tenure_months: Annotated[int | None, Field(ge=1, le=600)] = None
    compounding: CompoundingFrequency | None = None


class AssistantQuery(AuraModel):
    """A banking question to route through the workflow graph."""

    question: Annotated[str, Field(min_length=1, max_length=512)]
    #: Omit to detect from the question. An explicit value wins.
    language: Language | None = None
    top_k: Annotated[int | None, Field(ge=1, le=20)] = None
    calculation: CalculationInputsWrite | None = None
    #: When true, the retrieved evidence assessment is returned alongside the
    #: result. The claims already carry their citations.
    include_assessment: bool = False


class EmiRead(AuraModel):
    principal: Decimal
    annual_rate_percent: Decimal
    tenure_months: int
    monthly_emi: Decimal
    total_payment: Decimal
    total_interest: Decimal


class FdRead(AuraModel):
    principal: Decimal
    annual_rate_percent: Decimal
    tenure_months: int
    compounding: CompoundingFrequency
    maturity_amount: Decimal
    interest_earned: Decimal


class ComparisonCellRead(AuraModel):
    product: str
    #: `null` means the retrieved documents did not state this attribute for
    #: this product. It is NOT zero, not "none" and not inferred from the
    #: other product.
    value: str | None


class ComparisonRowRead(AuraModel):
    attribute: str
    values: list[ComparisonCellRead]


class AssistantResponse(AuraModel):
    question: str
    #: Which workflow ran, and the rule that selected it. The reason names the
    #: rule, never quotes the question.
    intent: Intent
    route_reason: str
    status: AssistantStatus
    message: str
    #: Assumptions, caveats and limitations. Always present.
    notes: list[str]
    #: The grounded answer, when an evidence-backed workflow ran. Carries the
    #: per-claim citations.
    answer: AnswerRead | None = None
    emi: EmiRead | None = None
    fd: FdRead | None = None
    calculation_inputs: CalculationInputsRead | None = None
    products: list[str] = Field(default_factory=list)
    comparison: list[ComparisonRowRead] = Field(default_factory=list)
    #: Only URLs read from a cited document's stored address. Never composed.
    official_urls: list[str] = Field(default_factory=list)
    #: Only when `include_assessment` was requested.
    retrieval_assessment: EvidenceAssessmentRead | None = None
    #: Set only when a follow-up reference was resolved from earlier turns.
    #: `None` means the question was taken exactly as typed. A client should
    #: show this: an answer about credit card fees in response to "what about
    #: its fees?" is only trustworthy if the user can see which product was
    #: understood, and correct it when the guess was wrong.
    resolved_question: str | None = None
    #: Products carried in from earlier turns to fill the reference.
    referents: list[str] = Field(default_factory=list)
    #: A reference was detected but nothing in the recent history resolved it.
    #: The question still ran, unresolved, and most likely abstained — so a
    #: client can explain the abstention as "I could not tell what 'it' meant"
    #: rather than "the documents do not cover this", which would be false.
    unresolved_reference: bool = False
