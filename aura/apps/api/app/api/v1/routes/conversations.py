"""Persistent conversation endpoints.

Every route resolves the tenant from `CurrentUser` and passes it to a
repository method that requires it. A conversation belonging to someone else
returns 404, never 403 — existence must not leak.

## How a turn is stored

`POST /conversations/{id}/messages` runs the same `AssistantService` the
standalone `/assistant/query` route runs, then stores both messages. The whole
submission is one transaction with a single commit at the end, so a failure
cannot leave a question in the thread with no reply beneath it. The standalone
endpoint is unchanged and still works without a conversation.

An assistant *workflow* failure is not an exception: the service returns
`status="failed"` and that is stored, because "AUra tried and could not
finish" is a true thing to have in a transcript. Only an unexpected error
rolls the turn back entirely.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.db.models import Conversation
from app.dependencies.auth import CurrentUser
from app.dependencies.config import get_app_settings
from app.dependencies.db import get_db_session
from app.repositories.conversations import ConversationRepository
from app.schemas.conversation import (
    ConversationCreate,
    ConversationDetail,
    ConversationPage,
    ConversationRead,
    ConversationUpdate,
    MessageCreate,
    MessageTurnRead,
)
from app.services.conversations.projections import (
    conversation_to_read as _conversation_to_read,
)
from app.services.conversations.projections import (
    message_to_read as _message_to_read,
)
from app.services.conversations.revalidation import revalidate_messages
from app.services.conversations.turns import DEFAULT_TITLE, run_turn

logger = get_logger(__name__)
router = APIRouter(prefix="/conversations", tags=["conversations"])


async def _load_or_404(
    repo: ConversationRepository, conversation_id: uuid.UUID, owner_id: uuid.UUID
) -> Conversation:
    conversation = await repo.get_for_owner(conversation_id, owner_id)
    if conversation is None:
        # Identical response whether the row is absent or another tenant's.
        raise NotFoundError("Conversation not found.")
    return conversation


# --------------------------------------------------------------------------- #
# Conversations
# --------------------------------------------------------------------------- #


@router.post(
    "",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
    summary="Open a conversation",
)
async def create_conversation(
    payload: ConversationCreate,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ConversationRead:
    repo = ConversationRepository(session)
    conversation = await repo.create(
        # The only source of tenant identity. There is no such request field.
        owner_id=user.id,
        title=payload.title or DEFAULT_TITLE,
    )
    # Projected before the commit, deliberately. `expire_on_commit` is on, so
    # reading a mapped attribute afterwards would trigger a lazy refresh —
    # synchronous IO on an async session, which raises `MissingGreenlet`.
    # Server defaults are already populated by the flush inside `create`.
    read = _conversation_to_read(conversation, 0)
    await session.commit()
    logger.info("conversation_created", conversation_id=str(read.id))
    return read


@router.get("", response_model=ConversationPage, summary="List conversations")
async def list_conversations(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    include_archived: Annotated[bool, Query()] = False,
) -> ConversationPage:
    repo = ConversationRepository(session)
    conversations = await repo.list_for_owner(
        user.id, limit=limit, offset=offset, include_archived=include_archived
    )
    total = await repo.count_for_owner(user.id, include_archived=include_archived)
    items = [
        _conversation_to_read(conversation, await repo.count_messages(conversation.id, user.id))
        for conversation in conversations
    ]
    return ConversationPage(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/{conversation_id}",
    response_model=ConversationDetail,
    summary="Fetch a conversation and its messages",
)
async def get_conversation(
    conversation_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> ConversationDetail:
    repo = ConversationRepository(session)
    conversation = await _load_or_404(repo, conversation_id, user.id)
    messages = await repo.list_messages(conversation.id, user.id, limit=limit, offset=offset)
    total = await repo.count_messages(conversation.id, user.id)
    # Re-check evidence before replaying. A stored answer is a statement about
    # the corpus as it was; approval can be withdrawn between the turn and the
    # reload, and replaying the card unchanged would show withdrawn material
    # as a current AU Bank answer.
    rendered = await revalidate_messages(
        session,
        user.id,
        [_message_to_read(message) for message in messages],
        settings.effective_corpus_mode,
    )
    return ConversationDetail(
        conversation=_conversation_to_read(conversation, total),
        messages=rendered,
        total_messages=total,
        limit=limit,
        offset=offset,
    )


@router.patch(
    "/{conversation_id}",
    response_model=ConversationRead,
    summary="Rename or archive a conversation",
)
async def update_conversation(
    conversation_id: uuid.UUID,
    payload: ConversationUpdate,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ConversationRead:
    if payload.title is None and payload.archived is None:
        raise ConflictError("Supply a title, an archived flag, or both.")

    repo = ConversationRepository(session)
    conversation = await _load_or_404(repo, conversation_id, user.id)

    if payload.title is not None:
        await repo.rename(conversation, payload.title)
    if payload.archived is not None:
        await repo.set_archived(conversation, archived=payload.archived)

    # `updated_at` carries `onupdate=func.now()`, so the UPDATE expires it and
    # the projection below would lazily reload it — synchronous IO on an async
    # session. Refreshing explicitly is the awaited version of that reload.
    await session.refresh(conversation)

    count = await repo.count_messages(conversation.id, user.id)
    # Projected before the commit; see `create_conversation`.
    read = _conversation_to_read(conversation, count)
    await session.commit()
    logger.info(
        "conversation_updated",
        conversation_id=str(read.id),
        archived=read.archived_at is not None,
    )
    return read


@router.delete(
    "/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Permanently delete a conversation",
)
async def delete_conversation(
    conversation_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Irreversible, and cascades to every message in the thread.

    Archiving is the ordinary lifecycle and is what the UI offers by default.
    This exists because a user who asks for their history to be destroyed is
    entitled to that, and a soft delete would not honour the request.
    """
    repo = ConversationRepository(session)
    conversation = await _load_or_404(repo, conversation_id, user.id)
    await repo.delete(conversation)
    await session.commit()
    logger.info("conversation_deleted", conversation_id=str(conversation_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- #
# Messages
# --------------------------------------------------------------------------- #


@router.post(
    "/{conversation_id}/messages",
    response_model=MessageTurnRead,
    status_code=status.HTTP_201_CREATED,
    summary="Ask a question inside a conversation",
)
async def create_message(
    conversation_id: uuid.UUID,
    payload: MessageCreate,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    response: Response,
) -> MessageTurnRead:
    """Run the workflow and store the question and its answer together.

    One transaction, one commit. If anything unexpected raises, the session
    dependency rolls back and the thread is left exactly as it was — no
    question stranded without a reply.
    """
    repo = ConversationRepository(session)
    conversation = await _load_or_404(repo, conversation_id, user.id)

    if conversation.archived_at is not None:
        raise ConflictError("This conversation is archived. Restore it before adding to it.")

    # Every client of the assistant goes through `run_turn`. The widget route
    # calls the same function with the same arguments, so neither can acquire
    # a grounding, credential or abstention behaviour the other lacks.
    outcome = await run_turn(
        session=session,
        settings=settings,
        conversation=conversation,
        user=user,
        payload=payload,
    )
    if outcome.replayed:
        response.status_code = status.HTTP_200_OK
    return outcome.turn
