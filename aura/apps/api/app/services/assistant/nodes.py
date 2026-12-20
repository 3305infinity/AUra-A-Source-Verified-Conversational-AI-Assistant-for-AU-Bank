"""The graph's nodes.

Each node is small and does one thing, because the value of putting this in a
state machine rather than an `if` chain is that each step is separately
testable and separately observable. A node that did retrieval *and* formatting
*and* state selection would give that up.

**No business logic lives here.** Retrieval, grounding, citation construction,
conflict detection and injection sanitisation all happen inside the existing
`AnswerService`, which these nodes call. Arithmetic happens inside the
`calculators` package. A node's job is to decide what to run, hand it the
right inputs, and translate its result into workflow state.

The evidence-backed workflows share one `evidence` node rather than each
calling `AnswerService` themselves. That is deliberate: it means there is
exactly one place where retrieval is invoked, so a future workflow cannot
quietly acquire its own retrieval path with its own filters.
"""

from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig

from app.core.logging import get_logger
from app.services.answers.aspects import ASPECTS
from app.services.answers.base import AnswerState, GeneratedAnswer
from app.services.answers.messages import MessageKey, for_language
from app.services.answers.service import AnswerRequest, AnswerService
from app.services.assistant.calculators.emi import CalculationError, calculate_emi
from app.services.assistant.calculators.fd import CompoundingFrequency, calculate_fd_maturity
from app.services.assistant.calculators.formatting import rupees
from app.services.assistant.intent import classify_intent
from app.services.assistant.parse import parse_calculation_inputs
from app.services.assistant.state import (
    AssistantState,
    AssistantStatus,
    CalculationInputs,
    ComparisonRow,
)
from app.services.assistant.topics import PRODUCT_LABELS, products_in_text
from app.services.retrieval.base import RetrievalError

logger = get_logger(__name__)

__all__ = [
    "NODE_NAMES",
    "classify_node",
    "comparison_node",
    "discovery_node",
    "eligibility_node",
    "emi_node",
    "evidence_node",
    "faq_node",
    "fd_node",
    "handoff_node",
    "official_link_node",
    "refusal_node",
]

#: The two refusals a routed-away question ends at.
#:
#: These used to be hardcoded English strings here, duplicating entries that
#: already existed — translated — in `answers/messages.py`. The duplicate was
#: the copy users actually read, so every Hindi and Hinglish account question
#: was refused in English while the Hindi text sat unused one module away.
#: Pointing at the table instead means there is one wording per message and
#: adding a language cannot miss these paths.
_HANDOFF_MESSAGE_KEY = MessageKey.ACCOUNT_SPECIFIC
_REFUSAL_MESSAGE_KEY = MessageKey.OUT_OF_DOMAIN

#: Said on an eligibility answer that actually stated criteria. Published
#: criteria are not a decision, and a reader who confuses the two may believe
#: they have been approved.
#:
#: Attached only when criteria were given — see `eligibility_node`. It used to
#: be attached unconditionally, so a question this workflow *abstained* on
#: ("What documents are required to open a savings account?", which the corpus
#: does not cover) answered "not enough evidence" and then warned the reader
#: not to mistake criteria for a lending decision. No criteria had been shown
#: and the question was not about lending. A caveat about something that was
#: never said is noise, and noise in this slot teaches people to skip the slot
#: where the real limitations appear.
_ELIGIBILITY_CAVEAT = (
    "These are published criteria, not a lending or approval decision. Meeting "
    "them does not mean an application will be approved, and only AU Bank can "
    "decide an individual application."
)


def _answer_service(config: RunnableConfig) -> AnswerService:
    """Pull the request-scoped service off the invocation config.

    Services are passed per invocation rather than captured at graph-build
    time because each carries a database session bound to one request. The
    compiled graph is a process-wide singleton and must hold no session.
    """
    configurable = config.get("configurable") or {}
    service = configurable.get("answer_service")
    if not isinstance(service, AnswerService):
        raise RuntimeError("Assistant graph invoked without an AnswerService.")
    return service


def _base_notes(answer: GeneratedAnswer | None) -> tuple[str, ...]:
    return tuple(answer.limitations) if answer is not None else ()


# --------------------------------------------------------------------------- #
# Routing
# --------------------------------------------------------------------------- #


async def classify_node(state: AssistantState) -> dict[str, Any]:
    """Decide which workflow handles this question."""
    supplied = state.get("requested_inputs") or CalculationInputs()
    complete = (
        supplied.principal is not None
        and supplied.annual_rate_percent is not None
        and supplied.tenure_months is not None
    )
    decision = classify_intent(state["question"], has_explicit_calculation=complete)
    logger.info(
        "assistant_intent_classified",
        intent=decision.intent.value,
        reason=decision.reason,
        # Never the question itself: it is a redacted key and can carry an
        # account number.
        question_chars=len(state["question"]),
    )
    return {
        "intent": decision.intent,
        "route_reason": decision.reason,
        "refusal_key": decision.refusal_key,
    }


# --------------------------------------------------------------------------- #
# Shared evidence acquisition
# --------------------------------------------------------------------------- #


async def evidence_node(state: AssistantState, config: RunnableConfig) -> dict[str, Any]:
    """Run the existing grounded answer pipeline once, for every evidence workflow.

    This is the only place the assistant touches retrieval. Tenant, approval
    and active-version filtering happen inside `AnswerService` in SQL, and the
    `owner_id` handed over comes from the authenticated caller.
    """
    service = _answer_service(config)
    try:
        result = await service.answer(
            AnswerRequest(
                question=state["question"],
                language=state.get("language"),
                top_k=state.get("top_k"),
            ),
            owner_id=state["owner_id"],
        )
    except RetrievalError as exc:
        # Type alone is not enough to act on: every provider outage looks like
        # `RetrievalError` here. The message and the chained cause stay out of
        # the user-facing text below but must reach the log.
        logger.warning(
            "assistant_retrieval_unavailable",
            error_type=type(exc).__name__,
            error=str(exc),
            cause_type=type(exc.__cause__).__name__ if exc.__cause__ else None,
            cause=str(exc.__cause__) if exc.__cause__ else None,
        )
        return {
            "retrieval": None,
            "answer": None,
            "status": AssistantStatus.FAILED,
            "message": (
                "Search is temporarily unavailable, so this question could not "
                "be answered from the documents. Please try again shortly."
            ),
            "notes": (),
        }

    return {"retrieval": result.retrieval, "answer": result.answer}


def _status_for(answer: GeneratedAnswer | None) -> AssistantStatus:
    """Map an answer state onto a workflow status.

    `GENERATION_FAILED` becomes `FAILED` rather than being smoothed into an
    abstention, because the two call for different things: one is retried, the
    other is rephrased.
    """
    if answer is None:
        return AssistantStatus.FAILED
    if answer.state is AnswerState.GENERATION_FAILED:
        return AssistantStatus.FAILED
    if answer.state in (AnswerState.INSUFFICIENT_EVIDENCE,):
        return AssistantStatus.INSUFFICIENT_EVIDENCE
    if answer.state is AnswerState.OUT_OF_SCOPE:
        return AssistantStatus.REFUSED
    return AssistantStatus.COMPLETED


# --------------------------------------------------------------------------- #
# Evidence-backed workflows
# --------------------------------------------------------------------------- #


async def faq_node(state: AssistantState) -> dict[str, Any]:
    """A. General banking FAQ. The answer pipeline's output, passed through."""
    if state.get("status") is AssistantStatus.FAILED:
        return {}
    answer = state.get("answer")
    return {
        "status": _status_for(answer),
        "message": answer.text if answer else "",
        "notes": _base_notes(answer),
    }


async def discovery_node(state: AssistantState) -> dict[str, Any]:
    """B. Product discovery.

    Names only products the retrieved evidence actually mentions, and keeps
    factual eligibility separate from preference matching — AUra can report
    what a document says a product requires; it cannot judge what suits
    someone, because it knows nothing about them and must not pretend to.
    """
    if state.get("status") is AssistantStatus.FAILED:
        return {}
    answer = state.get("answer")
    products = _products_in(answer)
    notes = [
        *_base_notes(answer),
        "Products listed are those named in the retrieved documents, not a "
        "complete catalogue of what AU Bank offers.",
        "This is not a recommendation. Suitability depends on circumstances "
        "AUra does not have; the published criteria are reported as written.",
    ]
    return {
        "products": products,
        "status": _status_for(answer),
        "message": answer.text if answer else "",
        "notes": tuple(notes),
    }


async def comparison_node(state: AssistantState) -> dict[str, Any]:
    """C. Product comparison, with absent values marked absent.

    A comparison table is the easiest place in a banking assistant to invent
    something, because an empty cell looks like a defect and the temptation is
    to fill it. Every cell here is either a claim the grounding layer verified
    or an explicit `None`.
    """
    if state.get("status") is AssistantStatus.FAILED:
        return {}
    answer = state.get("answer")
    products = _products_in(answer)
    rows = _comparison_rows(answer, products)

    notes = [
        *_base_notes(answer),
        "Only attributes supported by the retrieved documents are filled in. "
        "An attribute shown as unavailable was not found for that product and "
        "has NOT been inferred from the other product.",
    ]
    if len(products) < 2:
        notes.append(
            "Fewer than two products could be identified in the retrieved "
            "evidence, so no side-by-side comparison was produced."
        )
    return {
        "products": products,
        "comparison": rows,
        "status": _status_for(answer),
        "message": answer.text if answer else "",
        "notes": tuple(notes),
    }


async def eligibility_node(state: AssistantState) -> dict[str, Any]:
    """F. Eligibility criteria and required documents."""
    if state.get("status") is AssistantStatus.FAILED:
        return {}
    answer = state.get("answer")
    # The caveat guards against reading published criteria as an approval. If
    # no criteria were produced there is nothing to misread, so attaching it
    # would be a warning about an answer that was never given.
    stated_criteria = answer is not None and bool(answer.claims)
    notes = _base_notes(answer)
    return {
        "status": _status_for(answer),
        "message": answer.text if answer else "",
        "notes": (*notes, _ELIGIBILITY_CAVEAT) if stated_criteria else notes,
    }


async def official_link_node(state: AssistantState) -> dict[str, Any]:
    """G. Official pages and forms.

    URLs come only from the `source_url` of a citation on a verified claim —
    that is, from a row in the database belonging to an approved, active
    source. No URL is composed, guessed or completed from a pattern. A
    plausible-looking application URL is a phishing vector, and inventing one
    would be the single most dangerous thing this assistant could do.
    """
    if state.get("status") is AssistantStatus.FAILED:
        return {}
    answer = state.get("answer")
    urls: list[str] = []
    if answer is not None:
        for claim in answer.claims:
            for citation in claim.citations:
                if citation.source_url and citation.source_url not in urls:
                    urls.append(citation.source_url)

    if urls:
        status = _status_for(answer)
        note = (
            "URLs are the stored addresses of the approved documents this "
            "answer cites. No link was constructed or guessed."
        )
    else:
        status = AssistantStatus.INSUFFICIENT_EVIDENCE
        note = (
            "No official URL could be cited from the retrieved documents, so "
            "none is offered. Please use AU Bank's official website directly."
        )
    return {
        "official_urls": tuple(urls),
        "status": status,
        "message": answer.text if answer else "",
        "notes": (*_base_notes(answer), note),
    }


# --------------------------------------------------------------------------- #
# Calculators
# --------------------------------------------------------------------------- #


def _resolve_inputs(state: AssistantState) -> CalculationInputs:
    """Explicit request fields win; anything missing is parsed from the text.

    Explicit wins because a user who typed numbers into a form meant them,
    and parsing is a convenience for free-text questions, not an override.
    """
    supplied = state.get("requested_inputs") or CalculationInputs()
    parsed = parse_calculation_inputs(state["question"])

    inferred: list[str] = []

    principal = supplied.principal
    if principal is None and parsed.principal is not None:
        principal = parsed.principal
        inferred.append("principal")

    rate = supplied.annual_rate_percent
    if rate is None and parsed.annual_rate_percent is not None:
        rate = parsed.annual_rate_percent
        inferred.append("annual_rate_percent")

    tenure = supplied.tenure_months
    if tenure is None and parsed.tenure_months is not None:
        tenure = parsed.tenure_months
        inferred.append("tenure_months")

    compounding = supplied.compounding
    if compounding is None and parsed.compounding is not None:
        compounding = parsed.compounding
        inferred.append("compounding")

    return CalculationInputs(
        principal=principal,
        annual_rate_percent=rate,
        tenure_months=tenure,
        compounding=compounding,
        inferred_fields=tuple(inferred),
    )


def _missing(inputs: CalculationInputs) -> tuple[str, ...]:
    missing: list[str] = []
    if inputs.principal is None:
        missing.append("principal amount")
    if inputs.annual_rate_percent is None:
        missing.append("annual interest rate")
    if inputs.tenure_months is None:
        missing.append("tenure")
    return tuple(missing)


def _needs_input(inputs: CalculationInputs, missing: tuple[str, ...]) -> dict[str, Any]:
    return {
        "resolved_inputs": inputs,
        "status": AssistantStatus.NEEDS_INPUT,
        "message": (
            "To calculate this, the following is still needed: "
            + ", ".join(missing)
            + ". AUra does not know AU Bank's current rates and will not "
            "assume one, so the rate has to be supplied."
        ),
        "notes": (
            "No value was assumed for a missing input. A calculation shown "
            "with a guessed rate or tenure would look authoritative and be "
            "wrong.",
        ),
    }


async def emi_node(state: AssistantState) -> dict[str, Any]:
    """D. EMI. Deterministic `Decimal` arithmetic, never a model."""
    inputs = _resolve_inputs(state)
    missing = _missing(inputs)
    if missing:
        return _needs_input(inputs, missing)

    assert inputs.principal is not None
    assert inputs.annual_rate_percent is not None
    assert inputs.tenure_months is not None
    try:
        result = calculate_emi(inputs.principal, inputs.annual_rate_percent, inputs.tenure_months)
    except CalculationError as exc:
        logger.info("assistant_calculation_rejected", calculator="emi", reason=str(exc))
        return {
            "resolved_inputs": inputs,
            "status": AssistantStatus.NEEDS_INPUT,
            "message": str(exc),
            "notes": ("The inputs were rejected before any figure was produced.",),
        }

    return {
        "resolved_inputs": inputs,
        "calculation_emi": result,
        "status": AssistantStatus.COMPLETED,
        # Indian grouping, matching the card the sentence sits above. `{:,}`
        # would write 5,000,000 beside the card's 50,00,000 -- the same
        # number in two conventions, in one view.
        "message": (
            f"On a principal of {rupees(result.principal)} at "
            f"{result.annual_rate_percent}% a year over {result.tenure_months} "
            f"months, the equated monthly instalment is "
            f"{rupees(result.monthly_emi)}. Total repayment is "
            f"{rupees(result.total_payment)}, of which "
            f"{rupees(result.total_interest)} is interest."
        ),
        "notes": result.assumptions,
    }


async def fd_node(state: AssistantState) -> dict[str, Any]:
    """E. Fixed-deposit maturity. Deterministic `Decimal` arithmetic."""
    inputs = _resolve_inputs(state)
    missing = _missing(inputs)
    if missing:
        return _needs_input(inputs, missing)

    assert inputs.principal is not None
    assert inputs.annual_rate_percent is not None
    assert inputs.tenure_months is not None
    compounding = inputs.compounding or CompoundingFrequency.QUARTERLY
    try:
        result = calculate_fd_maturity(
            inputs.principal,
            inputs.annual_rate_percent,
            inputs.tenure_months,
            compounding,
        )
    except CalculationError as exc:
        logger.info("assistant_calculation_rejected", calculator="fd", reason=str(exc))
        return {
            "resolved_inputs": inputs,
            "status": AssistantStatus.NEEDS_INPUT,
            "message": str(exc),
            "notes": ("The inputs were rejected before any figure was produced.",),
        }

    notes = list(result.assumptions)
    if inputs.compounding is None:
        notes.insert(
            0,
            "No compounding frequency was given, so quarterly was used and is "
            "stated here. Quarterly is the common Indian default; it is NOT a "
            "statement about any particular AU Bank product.",
        )

    return {
        "resolved_inputs": inputs,
        "calculation_fd": result,
        "status": AssistantStatus.COMPLETED,
        "message": (
            f"A deposit of {rupees(result.principal)} at "
            f"{result.annual_rate_percent}% a year for {result.tenure_months} "
            f"months, compounded {result.compounding.value.replace('_', '-')}, "
            f"matures at {rupees(result.maturity_amount)}, including "
            f"{rupees(result.interest_earned)} of interest."
        ),
        "notes": tuple(notes),
    }


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #


async def handoff_node(state: AssistantState) -> dict[str, Any]:
    """H. Account and transaction requests. Refuse, then point somewhere real.

    No retrieval runs on this path. Nothing is fetched to answer a question
    that must not be answered from documents, which is the same ordering the
    answer layer uses for out-of-scope questions.
    """
    logger.info("assistant_handoff", question_chars=len(state["question"]))
    return {
        "status": AssistantStatus.HANDOFF,
        "message": for_language(_HANDOFF_MESSAGE_KEY, state["language"]),
        "notes": (
            "AUra has no access to accounts and cannot perform transactions. "
            "No account data was looked up to produce this response.",
        ),
    }


async def refusal_node(state: AssistantState) -> dict[str, Any]:
    """I. Out-of-scope and harmful requests.

    Both end here with `REFUSED`; only the wording differs, and which wording
    was chosen upstream arrives on the state. The route reason is logged so a
    harmful refusal is distinguishable in telemetry without the question —
    which is redacted and can carry an account number — ever being written.
    """
    key = state.get("refusal_key") or _REFUSAL_MESSAGE_KEY
    logger.info(
        "assistant_refused",
        question_chars=len(state["question"]),
        refusal=key.value,
        reason=state.get("route_reason", ""),
    )
    return {
        "status": AssistantStatus.REFUSED,
        "message": for_language(key, state["language"]),
        "notes": (),
    }


# --------------------------------------------------------------------------- #
# Helpers shared by the product workflows
# --------------------------------------------------------------------------- #

#: Product vocabulary used to label comparison columns. Matching is on the
#: retrieved text, so a label only appears when a document used the words.
#: Shared with follow-up reference resolution — see `assistant/topics.py` for
#: why there is exactly one copy of this table.
_PRODUCT_LABELS = PRODUCT_LABELS


def _products_in(answer: GeneratedAnswer | None) -> tuple[str, ...]:
    """Product labels actually present in the verified claims.

    NOTE ON ORDER. The shared helper returns labels in the order they appear
    in the text, where the private version this replaced returned them in the
    order of the vocabulary table. Comparison columns therefore now follow the
    order the answer mentions the products, which reads better next to the
    prose and is what a reader expects. Nothing depends on the old order.
    """
    if answer is None:
        return ()
    return products_in_text(" ".join(claim.text for claim in answer.claims))


def _comparison_rows(
    answer: GeneratedAnswer | None, products: tuple[str, ...]
) -> tuple[ComparisonRow, ...]:
    """Build one row per aspect, filling only cells the evidence supports.

    A cell is filled when a verified claim mentions both the product and the
    aspect. Anything else is `None` — including the common case where a
    document describes an attribute generally without naming a product, which
    must not be attributed to either.
    """
    if answer is None or len(products) < 2:
        return ()

    rows: list[ComparisonRow] = []
    for aspect in ASPECTS:
        values: list[tuple[str, str | None]] = []
        for product in products:
            matched: str | None = None
            for claim in answer.claims:
                lowered = claim.text.lower()
                product_terms = next(t for label, t in _PRODUCT_LABELS if label == product)
                if not any(term in lowered for term in product_terms):
                    continue
                if any(term in lowered for term in aspect.terms):
                    matched = claim.text
                    break
            values.append((product, matched))
        if any(value is not None for _, value in values):
            rows.append(ComparisonRow(attribute=aspect.label, values=tuple(values)))
    return tuple(rows)


#: Every node name, so the graph test can assert the compiled node set rather
#: than trusting that `graph.py` wired up what it meant to.
NODE_NAMES: tuple[str, ...] = (
    "classify",
    "evidence",
    "faq",
    "discovery",
    "comparison",
    "eligibility",
    "official_link",
    "emi",
    "fd",
    "handoff",
    "refusal",
)
