"""The workflow state, and what a workflow is allowed to put in it.

LangGraph state is a plain `TypedDict`, which makes it tempting to treat as a
scratchpad. It is not one here. Three rules hold throughout:

* **Inputs are set once, by the service, from authenticated context.** In
  particular `owner_id` is written by `AssistantService` from the verified
  caller and is never read from a request body. No node writes it.
* **No node writes evidence into state that it did not get from
  `RetrievalService`.** There is one retrieval pipeline and the tenant,
  approval and active-version filters live inside it.
* **Every terminal node sets `status`.** A state that reaches the end without
  one is a bug, not a default, and `AssistantService` raises rather than
  guessing what happened.

`question` is in state because workflows need it. It is never logged — the
logging layer redacts the key, and nodes log `question_chars` instead.
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import TypedDict

from app.services.answers.base import GeneratedAnswer, Language
from app.services.answers.messages import MessageKey
from app.services.assistant.calculators.emi import EmiResult
from app.services.assistant.calculators.fd import CompoundingFrequency, FdResult
from app.services.assistant.intent import Intent
from app.services.retrieval.service import RetrievalResponse

__all__ = [
    "AssistantState",
    "AssistantStatus",
    "CalculationInputs",
    "ComparisonRow",
]


class AssistantStatus(str, enum.Enum):
    """How a workflow ended.

    Separate from `AnswerState` on purpose. `AnswerState` describes what the
    *evidence* supported; this describes what the *workflow* did. A calculator
    run has no evidence at all and still succeeds, and a handoff is neither a
    success nor a failure of answering.
    """

    COMPLETED = "completed"
    #: Retrieval found nothing usable, or every claim failed verification.
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    #: A calculation was asked for without enough numbers to perform it.
    #: Deliberately not an error: the right response is to ask, never to
    #: assume a rate or a tenure.
    NEEDS_INPUT = "needs_input"
    #: Account-specific or transactional. Routed to an official channel.
    HANDOFF = "handoff"
    #: Outside what AUra covers.
    REFUSED = "refused"
    #: The workflow could not complete. Evidence, if any, is still returned.
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class CalculationInputs:
    """Numbers for a calculator, from the request or parsed from the question.

    Every field is optional because a partially specified request is a normal
    thing for a user to send, and the correct response is to name what is
    missing. `Decimal` rather than `float` all the way from the wire.
    """

    principal: Decimal | None = None
    annual_rate_percent: Decimal | None = None
    tenure_months: int | None = None
    compounding: CompoundingFrequency | None = None
    #: Which fields were parsed out of the question text rather than supplied
    #: explicitly. Surfaced to the caller so a misparse is visible rather than
    #: silently driving a quoted figure.
    inferred_fields: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ComparisonRow:
    """One attribute compared across products.

    `values` maps product label to what the evidence says. A product with no
    stated value maps to `None`, which the API renders as explicitly
    unavailable — never as a dash, a blank or a zero, each of which reads as a
    fact about the product.
    """

    attribute: str
    values: tuple[tuple[str, str | None], ...]


class AssistantState(TypedDict, total=False):
    """State threaded through the graph.

    `total=False` because nodes contribute different keys; the service seeds
    the inputs and asserts on the outputs.
    """

    # --- inputs, written once by AssistantService ---
    question: str
    owner_id: uuid.UUID
    language: Language
    top_k: int | None
    requested_inputs: CalculationInputs

    # --- routing, written by the classify node ---
    intent: Intent
    route_reason: str
    #: Which refusal wording the refusal node should use. Absent for every
    #: non-refusal route, and absent for an ordinary out-of-domain refusal,
    #: which keeps its existing default.
    refusal_key: MessageKey | None

    # --- shared retrieval, written by the retrieve node ---
    retrieval: RetrievalResponse | None
    answer: GeneratedAnswer | None

    # --- workflow products ---
    calculation_emi: EmiResult | None
    calculation_fd: FdResult | None
    resolved_inputs: CalculationInputs | None
    comparison: tuple[ComparisonRow, ...]
    products: tuple[str, ...]
    official_urls: tuple[str, ...]

    # --- terminal, set by every ending node ---
    status: AssistantStatus
    message: str
    notes: tuple[str, ...]
