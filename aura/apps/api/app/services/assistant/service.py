"""Running one assistant request through the graph.

This is the boundary between HTTP and orchestration. It does four things the
graph deliberately does not:

1. **Seeds tenant identity.** `owner_id` is written here, from the
   authenticated caller, and no node writes it. A request body cannot reach
   it — the schema has no such field and `extra="forbid"` rejects the attempt.
2. **Bounds execution.** A wall-clock timeout and a `recursion_limit`, on top
   of the graph already being acyclic.
3. **Refuses to invent an outcome.** If the graph somehow ends without a
   terminal status, that is a routing bug, and a bug must not be rendered as
   a confident empty answer. It becomes `FAILED` with evidence attached.
4. **Logs shapes, never content.** Question length, intent, status, counts.
   Never the question, the answer, or a retrieved passage.
5. **Resolves follow-up references before anything else reads the question.**
   Earlier turns are used to turn "what about its fees?" into a standalone
   question, which then runs through the ordinary pipeline — the same scope
   check, the same retrieval, the same grounding. There is no history-aware
   path with looser checks, and no prior assistant claim is ever treated as
   evidence. See `assistant/history.py`.
6. **Refuses a turn carrying a credential**, before retrieval and before any
   provider call. See `answers/credentials.py`.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.answers.base import GeneratedAnswer, Language
from app.services.answers.credentials import REFUSAL_MESSAGE, redact_credentials
from app.services.answers.language import detect_language
from app.services.answers.service import AnswerService
from app.services.assistant.calculators.emi import EmiResult
from app.services.assistant.calculators.fd import FdResult
from app.services.assistant.graph import get_assistant_graph
from app.services.assistant.history import (
    HistoryTurn,
    Resolution,
    resolve_references,
    select_history,
)
from app.services.assistant.intent import Intent
from app.services.assistant.multilingual import NormalisedQuery, normalise_query
from app.services.assistant.state import (
    AssistantState,
    AssistantStatus,
    CalculationInputs,
    ComparisonRow,
)
from app.services.retrieval.service import RetrievalResponse

logger = get_logger(__name__)

__all__ = ["AssistantRequest", "AssistantResult", "AssistantService"]


@dataclass(frozen=True, slots=True)
class AssistantRequest:
    question: str
    language: Language | None = None
    top_k: int | None = None
    #: Explicit calculator inputs. Optional: a free-text question can carry
    #: them instead, and anything still missing is asked for rather than
    #: assumed.
    calculation: CalculationInputs | None = None
    #: Earlier turns in this conversation, oldest first, already loaded by an
    #: owner-scoped query. Used ONLY to resolve references in `question` into
    #: a standalone question; never used as evidence and never sent to a
    #: provider. See `assistant/history.py`.
    history: tuple[HistoryTurn, ...] = ()


@dataclass(frozen=True, slots=True)
class AssistantResult:
    intent: Intent
    route_reason: str
    status: AssistantStatus
    message: str
    notes: tuple[str, ...]
    answer: GeneratedAnswer | None
    retrieval: RetrievalResponse | None
    emi: EmiResult | None
    fd: FdResult | None
    resolved_inputs: CalculationInputs | None
    products: tuple[str, ...]
    comparison: tuple[ComparisonRow, ...]
    official_urls: tuple[str, ...]
    #: The question actually retrieved for. Differs from what the user typed
    #: only when a follow-up reference was resolved. Reported so a client can
    #: show what was understood instead of leaving a user to guess why an
    #: answer is about a product they did not name in this turn.
    resolved_question: str = ""
    #: Products pulled from earlier turns to fill a reference.
    referents: tuple[str, ...] = ()
    #: A reference was found but history offered nothing to resolve it with.
    unresolved_reference: bool = False
    #: The language the answer was produced in, detected from what the user
    #: typed rather than from the augmented retrieval query.
    language: Language = Language.ENGLISH
    #: What retrieval actually searched for, when Hindi or Hinglish terms were
    #: augmented with their English equivalents. Empty when unchanged.
    normalised_query: str = ""
    #: `(source term, english term)` pairs, so a reader can audit why a Hindi
    #: question matched an English document.
    term_mappings: tuple[tuple[str, str], ...] = ()


#: The graph is acyclic, so the longest path is START -> classify -> evidence
#: -> workflow -> END. This is a backstop against a future edit introducing a
#: cycle, not the primary bound.
_RECURSION_LIMIT = 16

_FAILURE_MESSAGE = (
    "This request could not be completed. Any supporting evidence found is "
    "returned so it can be read directly."
)


class AssistantService:
    """Runs the banking workflow graph for one authenticated tenant."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._settings = settings
        self._answers = AnswerService(session, settings)
        self._graph = get_assistant_graph()

    async def run(self, request: AssistantRequest, owner_id: uuid.UUID) -> AssistantResult:
        question = request.question.strip()[: self._settings.answer_max_question_chars]

        # A credential never reaches retrieval, a provider, or the graph. This
        # runs before everything because the right handling of "my OTP is
        # 448190" is to refuse the turn, not to answer the question wrapped
        # around it. The route separately redacts before storing.
        _, credential_findings = redact_credentials(question)
        if credential_findings:
            logger.warning(
                "assistant_credential_refused",
                kinds=sorted({finding.kind.value for finding in credential_findings}),
                # Kinds only. The values are the thing being protected.
            )
            return _credential_refusal()

        resolution = resolve_references(
            question,
            select_history(
                request.history,
                max_turns=self._settings.conversation_history_turns,
                max_chars=self._settings.conversation_history_max_chars,
            ),
        )
        # The resolved text is what the rest of the system sees. Truncated
        # again because resolution appends to it, and the provider bound has
        # to hold for the string that actually travels.
        question = resolution.question[: self._settings.answer_max_question_chars]

        if resolution.was_rewritten:
            logger.info(
                "assistant_reference_resolved",
                referents=list(resolution.referents),
                history_turns=len(request.history),
                # Never the question text.
            )

        # Language is detected from what the USER TYPED, before any
        # augmentation. Detecting it from the normalised query would be
        # self-defeating: that string has English banking terms appended to
        # it, so a short Hindi question would tip over into English and get
        # answered in a language the user did not use.
        #
        # An explicit `request.language` still wins — a user who picked Hindi
        # in the UI means it, even for a question that looks English.
        language = request.language or detect_language(resolution.original)

        # Normalisation is computed here but NOT substituted into the question
        # the graph runs on.
        #
        # It is computed so the result can report `normalised_query` and
        # `term_mappings` — the audit trail for why a Hindi question reached
        # an English passage. It is *applied* one layer down, inside
        # `AnswerService`, immediately before retrieval and nowhere else.
        #
        # Seeding the augmented string here instead would hand it to intent
        # routing and to the scope classifier, both of which must read the
        # user's own words: an appended "loan" or "minimum balance" is
        # vocabulary the user never typed, and routing decisions — including
        # the account-specific refusal — should not turn on it. It would also
        # make every logged question length the augmented one.
        normalised = normalise_query(question, language=language)

        seed: AssistantState = {
            "question": question,
            # Written here, from the verified caller. Never from a request.
            "owner_id": owner_id,
            "top_k": request.top_k,
            "requested_inputs": request.calculation or CalculationInputs(),
            # Always seeded, rather than only when the request named one, so
            # the language is decided once — from what the user typed — and
            # every node downstream agrees with it.
            "language": language,
        }

        try:
            final = await asyncio.wait_for(
                self._graph.ainvoke(
                    seed,
                    config={
                        "configurable": {"answer_service": self._answers},
                        "recursion_limit": _RECURSION_LIMIT,
                    },
                ),
                timeout=self._settings.assistant_timeout_seconds,
            )
        except TimeoutError:
            logger.warning(
                "assistant_timeout",
                timeout_seconds=self._settings.assistant_timeout_seconds,
                question_chars=len(question),
            )
            return _failed(Intent.FAQ, "workflow timed out", language)
        except Exception as exc:
            # A node raising must not surface as a 500 carrying an internal
            # traceback to a caller. The type name is logged; the message is
            # not, because an exception string can quote the evidence or the
            # question that triggered it.
            logger.warning(
                "assistant_workflow_error",
                error_type=type(exc).__name__,
                question_chars=len(question),
            )
            return _failed(Intent.FAQ, "workflow error", language)

        # `ainvoke` is typed as returning the output schema or `Any`. The cast
        # records what the graph actually returns; `_collect` then uses `.get`
        # for every key rather than trusting the shape.
        return self._collect(cast(AssistantState, final), resolution, normalised)

    def _collect(
        self,
        final: AssistantState,
        resolution: Resolution,
        normalised: NormalisedQuery,
    ) -> AssistantResult:
        intent = final.get("intent", Intent.FAQ)
        status = final.get("status")
        if status is None:
            # Unreachable by construction: every terminal node sets a status.
            # If it happens, the graph is wrong, and the safe reading is that
            # nothing was established.
            logger.error("assistant_missing_status", intent=intent.value)
            status = AssistantStatus.FAILED

        answer = final.get("answer")
        message = final.get("message") or ""
        if status is AssistantStatus.FAILED and not message:
            message = _FAILURE_MESSAGE

        logger.info(
            "assistant_completed",
            intent=intent.value,
            status=status.value,
            claims=len(answer.claims) if answer else 0,
            conflicts=len(answer.conflicts) if answer else 0,
            products=len(final.get("products", ())),
            urls=len(final.get("official_urls", ())),
        )

        return AssistantResult(
            intent=intent,
            route_reason=final.get("route_reason", ""),
            status=status,
            message=message,
            notes=final.get("notes", ()),
            answer=answer,
            retrieval=final.get("retrieval"),
            emi=final.get("calculation_emi"),
            fd=final.get("calculation_fd"),
            resolved_inputs=final.get("resolved_inputs"),
            products=final.get("products", ()),
            comparison=final.get("comparison", ()),
            official_urls=final.get("official_urls", ()),
            resolved_question=resolution.question,
            referents=resolution.referents,
            unresolved_reference=resolution.unresolved_reference,
            language=normalised.language,
            normalised_query=(normalised.normalised if normalised.was_augmented else ""),
            term_mappings=tuple(
                (mapping.source, mapping.english) for mapping in normalised.mappings
            ),
        )


def _credential_refusal() -> AssistantResult:
    """Refuse a turn carrying a credential, without answering around it.

    `HANDOFF` rather than `FAILED`: nothing went wrong, a rule was applied,
    and the correct next step is a bank channel — if a live credential was
    typed here it needs changing, which only the bank can do. A client should
    not offer a retry. No evidence is attached because none was gathered: the
    refusal happens before retrieval.
    """
    return AssistantResult(
        intent=Intent.ACCOUNT_HANDOFF,
        route_reason="credential detected in question",
        status=AssistantStatus.HANDOFF,
        message=REFUSAL_MESSAGE,
        notes=(),
        answer=None,
        retrieval=None,
        emi=None,
        fd=None,
        resolved_inputs=None,
        products=(),
        comparison=(),
        official_urls=(),
    )


def _failed(
    intent: Intent,
    reason: str,
    language: Language = Language.ENGLISH,
) -> AssistantResult:
    """A workflow that did not finish.

    `language` is carried through so a Hindi user's failure notice is not
    the one case where the assistant silently switches to English.
    """
    return AssistantResult(
        intent=intent,
        route_reason=reason,
        status=AssistantStatus.FAILED,
        message=_FAILURE_MESSAGE,
        notes=(),
        answer=None,
        retrieval=None,
        emi=None,
        fd=None,
        resolved_inputs=None,
        products=(),
        comparison=(),
        official_urls=(),
        language=language,
    )
