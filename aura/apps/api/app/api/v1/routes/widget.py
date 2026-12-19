"""The public widget boundary.

Everything here is reachable by an anonymous browser on a customer's website.
That single fact drives every decision in this module:

* **The widget id is in the path, not the body.** A CORS preflight carries no
  body, so the only way the server can decide which origins are allowed before
  answering `OPTIONS` is to read the widget id out of the URL.
* **Unknown, revoked and not-configured all return 404.** §5.9 asks that
  enumeration not expose tenant information. Three indistinguishable responses
  is the cheapest way to guarantee it.
* **No endpoint here accepts an owner, tenant or user id.** §5.10. The tenant
  is the session's own synthetic user and comes from the verified token.
* **Nothing here answers questions.** `run_turn` does, the same function the
  first-party route calls, so the widget cannot drift away from the grounding,
  scope and credential checks (§2).

Routes deliberately *not* here: listing conversations, reading a conversation
back, deleting, renaming, analytics, anything admin. A widget visitor can
start one thread, ask in it, and judge the answers. Transcript replay is not
offered -- the page keeps its own messages in memory for the life of the
session, and an anonymous endpoint that returns a conversation by id is a
conversation id worth guessing.

These are absent rather than refused. An unregistered path 404s on its own,
with no handler to review and no handler to get wrong later.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.db.models import Widget
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.dependencies.widget import PublicWidget, WidgetCtx
from app.repositories.conversations import ConversationRepository
from app.repositories.feedback import FeedbackRepository
from app.schemas.conversation import ConversationRead, MessageCreate, MessageTurnRead
from app.schemas.feedback import FeedbackRead, FeedbackWrite
from app.schemas.widget import (
    WidgetAppearance,
    WidgetPublicConfig,
    WidgetSessionRead,
)
from app.services.answers.credentials import find_credentials
from app.services.conversations.projections import conversation_to_read
from app.services.conversations.turns import DEFAULT_TITLE, run_turn
from app.services.widget.tokens import SCOPE_ASK, SCOPE_FEEDBACK, issue_session_token

logger = get_logger(__name__)
router = APIRouter(prefix="/widget", tags=["widget"])

#: Emitted with every public config and rendered by the widget. Not a
#: configuration option: a customer cannot shorten it, restyle it away or
#: replace it, because there is no field through which to do so.
PLATFORM_DISCLAIMER = (
    "AUra provides general information from published banking documents. "
    "It cannot access your account, make transactions, or give financial advice. "
    "Always confirm details with AU Bank before acting on them."
)


def _public_config(widget: Widget, settings: Settings) -> WidgetPublicConfig:
    """Project a widget row into the anonymous view.

    `appearance` is revalidated on the way out rather than passed through from
    JSONB. A row written by an older build, or edited directly in the database,
    cannot deliver a field the current schema would have rejected — which
    matters because these values are interpolated into a stylesheet on someone
    else's page.
    """
    return WidgetPublicConfig(
        widget_id=widget.public_id,
        appearance=WidgetAppearance.model_validate(widget.config or {}),
        disclaimer=PLATFORM_DISCLAIMER,
        max_messages=settings.widget_max_messages_per_session,
    )


@router.get(
    "/{widget_id}/config",
    response_model=WidgetPublicConfig,
    summary="Public widget configuration",
)
async def widget_config(
    widget: PublicWidget,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> WidgetPublicConfig:
    """Everything the widget needs to render before anyone has said anything.

    Separate from session creation so a page can paint the launcher without
    minting a token for a visitor who may never click it. That is the whole
    reason this endpoint exists: no session, no synthetic user row, no
    conversation, for the common case of a page view with no interaction.
    """
    return _public_config(widget, settings)


@router.post(
    "/{widget_id}/session",
    response_model=WidgetSessionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Open an anonymous widget session",
)
async def open_session(
    widget: PublicWidget,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> WidgetSessionRead:
    """Mint a short-lived, narrowly-scoped session token.

    There is no credential to present and none is asked for. What bounds this
    endpoint is the origin check, the rate limiter and the fact that what it
    hands out is authority over a brand-new empty tenant and nothing else.

    No database row is written here. The session's synthetic user is created
    lazily on first use, so a flood of session requests costs signatures rather
    than rows.
    """
    token, session = issue_session_token(settings, widget.public_id)
    return WidgetSessionRead(
        token=token,
        expires_in=settings.widget_session_ttl_seconds,
        config=_public_config(widget, settings),
    )


@router.post(
    "/{widget_id}/conversations",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
    summary="Start the session's conversation",
)
async def start_conversation(
    context: WidgetCtx,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ConversationRead:
    context.require(SCOPE_ASK)
    repo = ConversationRepository(session)
    # Title is set from the first question by `run_turn`, exactly as it is
    # for a signed-in user.
    conversation = await repo.create(owner_id=context.user.id, title=DEFAULT_TITLE)
    await session.commit()
    logger.info("widget_conversation_started", widget_id=context.widget.public_id)
    return conversation_to_read(conversation, 0)


@router.post(
    "/{widget_id}/conversations/{conversation_id}/messages",
    response_model=MessageTurnRead,
    status_code=status.HTTP_201_CREATED,
    summary="Ask a question from the widget",
)
async def ask(
    conversation_id: uuid.UUID,
    payload: MessageCreate,
    context: WidgetCtx,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    response: Response,
) -> MessageTurnRead:
    """Answer a question. Identical machinery to the first-party route.

    The conversation is loaded with `context.user.id`, which is the *session's*
    synthetic tenant, so a conversation id belonging to another session, to the
    widget's owner, or to a signed-in customer is a 404 by the same predicate
    that has protected the first-party API since Phase 0.
    """
    context.require(SCOPE_ASK)
    repo = ConversationRepository(session)
    conversation = await repo.get_for_owner(conversation_id, context.user.id)
    if conversation is None:
        raise NotFoundError("Conversation not found.")

    # A ceiling on one anonymous thread. The rate limiter bounds requests per
    # minute; this bounds the total an unauthenticated visitor can accumulate,
    # which is what stops a single long-lived session from being an unbounded
    # resource.
    stored = await repo.count_messages(conversation.id, context.user.id)
    if stored >= settings.widget_max_messages_per_session * 2:
        raise ConflictError("This conversation has reached its limit. Start a new one to continue.")

    outcome = await run_turn(
        session=session,
        settings=settings,
        conversation=conversation,
        user=context.user,
        payload=payload,
        # Search the widget owner's documents, store under the visitor's own
        # tenant. See `run_turn` for why these are two different owners.
        corpus_owner_id=context.widget.owner_id,
    )
    if outcome.replayed:
        response.status_code = status.HTTP_200_OK
    return outcome.turn


@router.put(
    "/{widget_id}/messages/{message_id}/feedback",
    response_model=FeedbackRead,
    summary="Rate an answer from the widget",
)
async def submit_feedback(
    message_id: uuid.UUID,
    payload: FeedbackWrite,
    context: WidgetCtx,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    response: Response,
) -> FeedbackRead:
    """Mark an answer helpful or not.

    Same rules as the first-party endpoint: one record per answer, correctable,
    and the comment is screened for credentials **before** the row is written
    rather than redacted afterwards. A comment box underneath a banking answer
    on a public website is the single likeliest place in this product for
    someone to paste an OTP.
    """
    context.require(SCOPE_FEEDBACK)

    # The first-party handler's own helpers, not re-implementations. The
    # snapshot a widget visitor's feedback carries -- which answer, which
    # source versions, which language -- has to be the same snapshot the
    # signed-in route records, or the admin feedback queue would show two
    # shapes of row and the widget's would be the lossy one.
    from app.api.v1.routes.feedback import (
        _answer_language,
        _cited_source_versions,
        _to_read,
    )

    repo = FeedbackRepository(session)
    message = await repo.assistant_message_for_owner(message_id, context.user.id)
    if message is None:
        # Covers "not yours", "does not exist" and "is your own question".
        raise NotFoundError("Answer not found.")

    comment = payload.comment.strip() if payload.comment else None
    if comment:
        findings = find_credentials(comment)
        if findings:
            logger.warning(
                "widget_feedback_credential_refused",
                kinds=sorted({f.kind.value for f in findings}),
            )
            raise ValidationError(
                "This comment appears to contain confidential information such as "
                "an OTP, PIN, password, CVV or full card number. It has not been "
                "saved. Never share those with anyone, including this assistant."
            )

    row, created = await repo.upsert(
        message_id=message_id,
        conversation_id=message.conversation_id,
        owner_id=context.user.id,
        rating=payload.rating,
        reason=payload.reason,
        comment=comment,
        answer_status=message.status,
        answer_intent=message.intent,
        answer_language=_answer_language(message.payload),
        cited_source_version_ids=_cited_source_versions(message.payload),
    )
    await session.commit()

    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    logger.info(
        "widget_feedback_recorded",
        widget_id=context.widget.public_id,
        rating=row.rating.value,
        created=created,
        has_comment=comment is not None,
    )
    return _to_read(row)
