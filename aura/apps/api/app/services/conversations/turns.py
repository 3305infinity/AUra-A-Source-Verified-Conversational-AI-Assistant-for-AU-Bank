"""The one place a question becomes a stored answer.

Why this module exists
----------------------
Request X §2 says the widget must not introduce "an alternative
answer-generation path that bypasses the existing grounding, scope, security or
refusal checks". The reliable way to honour that is not to review two code
paths for parity — it is to have one path.

This function was lifted verbatim out of `routes/conversations.py`. The
first-party route and the public widget route both call it and neither contains
any answering logic of its own, so a change to grounding, credential handling,
history or abstention lands on both at once and cannot land on one. A reviewer
checking "does the widget skip a safety check" has one function to read.

The ordering below is load-bearing and is preserved exactly as it was:

1. Idempotency is checked before any work, so a retried submission costs no
   retrieval round trip and cannot store a second, differently-worded answer.
2. Credentials are redacted **before** the row is written, not on the way out.
   A conversation row is durable and gets backed up; redacting at render time
   would leave the OTP in PostgreSQL forever.
3. The assistant receives the **original** text, not the redacted form, so it
   can recognise the credential and tell the user to rotate it. Handing it the
   redacted text would erase the evidence and produce an ordinary answer
   wrapped around the secret.
4. History is read after the user turn is flushed, which is harmless: the
   just-added question is the one being answered.
5. One transaction, one commit at the end. A failure cannot strand a question
   with no reply beneath it.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import Conversation, MessageRole, User
from app.repositories.conversations import ConversationRepository
from app.schemas.conversation import MessageCreate, MessageTurnRead
from app.services.answers.credentials import redact_credentials
from app.services.assistant.history import HistoryTurn, TurnRole
from app.services.assistant.service import AssistantRequest, AssistantService
from app.services.assistant.state import CalculationInputs
from app.services.conversations.projections import conversation_to_read, message_to_read
from app.services.conversations.revalidation import revalidate_messages

logger = get_logger(__name__)

DEFAULT_TITLE = "New conversation"


@dataclass(frozen=True, slots=True)
class TurnOutcome:
    """The stored turn, plus whether it was a replay.

    `replayed` is separate from the payload because the caller has to set a
    different HTTP status (200 rather than 201) and a service should not be
    reaching into a `Response` object to do that.
    """

    turn: MessageTurnRead
    replayed: bool


def title_from_question(question: str) -> str:
    """Derive a thread title from its first question.

    Truncation is on a word boundary where one is available, because a title
    cut mid-word reads like corrupted data. No model is involved.
    """
    collapsed = " ".join(question.split())
    if len(collapsed) <= 60:
        return collapsed or DEFAULT_TITLE
    clipped = collapsed[:60]
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0]
    return f"{clipped}…"


async def run_turn(
    *,
    session: AsyncSession,
    settings: Settings,
    conversation: Conversation,
    user: User,
    payload: MessageCreate,
    corpus_owner_id: uuid.UUID | None = None,
) -> TurnOutcome:
    """Answer `payload.question` inside `conversation` and store both turns.

    The caller is responsible for having proven that `conversation` belongs to
    `user`. This function re-passes `user.id` to every repository call rather
    than trusting the conversation object, so a caller that got that wrong
    still cannot read another tenant's history.

    Two owners, deliberately separate
    ---------------------------------
    `user` owns the **conversation**: the stored turns, the history, the
    feedback. `corpus_owner_id` owns the **documents** retrieval searches.

    For a signed-in user they are the same tenant and `corpus_owner_id`
    defaults to `user.id`, which is exactly the behaviour this function had
    before the parameter existed.

    For a widget they differ, and they have to. The visitor is an anonymous
    tenant of one -- that is what keeps two visitors from reading each other's
    threads -- but an anonymous tenant owns no banking documents, so a widget
    scoped to its own corpus could only ever abstain. The widget therefore
    reads the *owner's* corpus and writes to its own conversation space.

    The consequence is worth stating because it is a publishing decision, not
    an implementation detail: **registering a widget exposes that tenant's
    indexed corpus to anyone who can load the page.** It is documented in
    `docs/widget-security.md` under that heading.
    """
    repo = ConversationRepository(session)

    # ---- idempotency ----------------------------------------------------
    if payload.client_message_id is not None:
        existing = await repo.find_turn_by_client_id(
            conversation.id, user.id, payload.client_message_id
        )
        user_turn = next((m for m in existing if m.role is MessageRole.USER), None)
        assistant_turn = next((m for m in existing if m.role is MessageRole.ASSISTANT), None)
        if user_turn is not None and assistant_turn is not None:
            logger.info("conversation_message_replayed", conversation_id=str(conversation.id))
            # A retry replays a *stored* turn, so it gets the same evidence
            # re-check a thread reload gets. Without it, a client that retried
            # after approval was withdrawn would be handed the withdrawn
            # answer as though it had just been produced.
            replayed_user, replayed_assistant = await revalidate_messages(
                session,
                corpus_owner_id or user.id,
                [message_to_read(user_turn), message_to_read(assistant_turn)],
                settings.effective_corpus_mode,
            )
            return TurnOutcome(
                turn=MessageTurnRead(
                    conversation=conversation_to_read(
                        conversation, await repo.count_messages(conversation.id, user.id)
                    ),
                    user_message=replayed_user,
                    assistant_message=replayed_assistant,
                    idempotent_replay=True,
                ),
                replayed=True,
            )

    # ---- credentials ----------------------------------------------------
    question_to_store, credentials = redact_credentials(payload.question)
    if credentials:
        logger.warning(
            "conversation_credential_redacted",
            conversation_id=str(conversation.id),
            kinds=sorted({finding.kind.value for finding in credentials}),
            # Kinds and counts only; never the matched value.
        )

    user_message = await repo.add_message(
        conversation=conversation,
        role=MessageRole.USER,
        content=question_to_store,
        client_message_id=payload.client_message_id,
    )

    # ---- multi-turn context ---------------------------------------------
    history = tuple(
        HistoryTurn(
            role=TurnRole.USER if message.role is MessageRole.USER else TurnRole.ASSISTANT,
            content=message.content,
        )
        for message in await repo.recent_messages(
            conversation.id,
            user.id,
            # One extra, because the turn just written is in this window and
            # should not displace a genuinely earlier one.
            limit=settings.conversation_history_turns + 1,
        )
        if message.id != user_message.id
    )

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

    # Deferred: `routes/assistant.py` imports this package, so importing it at
    # module scope would close an import cycle. These two helpers are pure
    # projections of an `AssistantResult` and belong with the route that first
    # needed them.
    from app.api.v1.routes.assistant import _attach_assessment, _result_to_response

    service = AssistantService(session, settings)
    # Measured around the assistant call only, so the figure means "how long
    # did answering take" rather than "how long did the HTTP request take".
    started = time.perf_counter()
    result = await service.run(
        AssistantRequest(
            # The ORIGINAL, not the redacted form. See the module docstring.
            question=payload.question,
            language=payload.language,
            top_k=payload.top_k,
            calculation=calculation,
            history=history,
        ),
        # The corpus to search. Not necessarily the conversation's owner.
        owner_id=corpus_owner_id or user.id,
    )
    latency_ms = int((time.perf_counter() - started) * 1000)

    assistant_response = _result_to_response(question_to_store, result)
    if payload.include_assessment:
        _attach_assessment(assistant_response, result)
    # `mode="json"` is what keeps money exact: Pydantic serialises `Decimal` to
    # a string here, so an instalment is stored as "10746.95" and never passes
    # through a float on its way into JSONB.
    stored_payload = assistant_response.model_dump(mode="json")

    assistant_message = await repo.add_message(
        conversation=conversation,
        role=MessageRole.ASSISTANT,
        content=result.message,
        intent=result.intent.value,
        status=result.status.value,
        payload=stored_payload,
        client_message_id=payload.client_message_id,
        latency_ms=latency_ms,
    )

    # First question names the thread, unless the user already named it.
    if conversation.title == DEFAULT_TITLE:
        await repo.rename(conversation, title_from_question(question_to_store))
    await repo.touch(conversation)

    # `touch` expires `updated_at`; refresh it with an awaited round trip
    # rather than letting the projection trigger a lazy one.
    await session.refresh(conversation)

    count = await repo.count_messages(conversation.id, user.id)
    # A freshly produced answer is grounded by construction, so this normally
    # returns `supported` unchanged. It runs anyway, because the alternative
    # is that `evidence_status` means something different on the POST response
    # than on the reload of the same turn, and a client would have to know
    # which one it was looking at.
    fresh_user, fresh_assistant = await revalidate_messages(
        session,
        corpus_owner_id or user.id,
        [message_to_read(user_message), message_to_read(assistant_message)],
        settings.effective_corpus_mode,
    )
    turn = MessageTurnRead(
        conversation=conversation_to_read(conversation, count),
        user_message=fresh_user,
        assistant_message=fresh_assistant,
        idempotent_replay=False,
    )

    await session.commit()

    logger.info(
        "conversation_message_stored",
        conversation_id=str(turn.conversation.id),
        intent=result.intent.value,
        status=result.status.value,
        # The question itself is never logged - only its shape (SEC-10).
        question_length=len(payload.question),
    )
    return TurnOutcome(turn=turn, replayed=False)
