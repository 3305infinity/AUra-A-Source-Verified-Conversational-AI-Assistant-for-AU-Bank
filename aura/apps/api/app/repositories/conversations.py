"""Conversation repository.

Same rule as every other repository here: `owner_id` is a required argument on
every method and is applied as a WHERE predicate. There is deliberately no
`get(conversation_id)` without an owner — an un-scoped accessor is the exact
shape that produced Phase 0 SEC-03, and not writing one means a caller cannot
reach for it by accident.

The database backs this up independently. `conversation_messages` points at
`conversations(id, owner_id)` with a composite foreign key, so a message
cannot be attached to another tenant's thread even if a predicate here were
wrong.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation, ConversationMessage, MessageRole


class ConversationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ----------------------------------------------------------------- reads

    async def get_for_owner(
        self, conversation_id: uuid.UUID, owner_id: uuid.UUID
    ) -> Conversation | None:
        """Fetch one conversation, scoped to its owner.

        Returns None both when the row does not exist and when it belongs to
        someone else. The route maps both to 404, so a probing client cannot
        tell a real id it may not see from one that was never issued.
        """
        stmt = select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.owner_id == owner_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int = 20,
        offset: int = 0,
        include_archived: bool = False,
    ) -> Sequence[Conversation]:
        stmt = select(Conversation).where(Conversation.owner_id == owner_id)
        if not include_archived:
            stmt = stmt.where(Conversation.archived_at.is_(None))
        stmt = stmt.order_by(Conversation.updated_at.desc()).limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def count_for_owner(self, owner_id: uuid.UUID, *, include_archived: bool = False) -> int:
        stmt = select(func.count(Conversation.id)).where(Conversation.owner_id == owner_id)
        if not include_archived:
            stmt = stmt.where(Conversation.archived_at.is_(None))
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def list_messages(
        self,
        conversation_id: uuid.UUID,
        owner_id: uuid.UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[ConversationMessage]:
        """Oldest first: a transcript reads forwards, and the client renders
        it in the order it is given rather than re-sorting.

        `role` is the tiebreaker, not `id`. Two rows written in the same
        transaction can still share a timestamp, and ordering by a random UUID
        would let an answer sort above its own question. The native enum
        orders by declaration, so USER precedes ASSISTANT.
        """
        stmt = (
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.owner_id == owner_id,
            )
            .order_by(ConversationMessage.created_at, ConversationMessage.role)
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def count_messages(self, conversation_id: uuid.UUID, owner_id: uuid.UUID) -> int:
        stmt = select(func.count(ConversationMessage.id)).where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.owner_id == owner_id,
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def recent_messages(
        self,
        conversation_id: uuid.UUID,
        owner_id: uuid.UUID,
        *,
        limit: int,
    ) -> Sequence[ConversationMessage]:
        """The newest `limit` messages, returned oldest first.

        `list_messages` cannot do this job. It pages from the *start* of a
        thread, so asking it for the latest turns of a long conversation means
        counting first and then offsetting — two round trips, and a race if a
        turn lands between them. This orders descending, takes the limit, and
        reverses in Python, which is one query and consistent by construction.

        `owner_id` is required, as on every method here. There is no unscoped
        variant to reach for, which is what makes it impossible to load
        another tenant's turns into a prompt: the filter is not a convention
        applied at call sites, it is the only signature available.

        A limit of 0 returns nothing without touching the database — the
        configuration that disables multi-turn context should also stop paying
        for the read.
        """
        if limit <= 0:
            return []

        stmt = (
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.owner_id == owner_id,
            )
            # Descending on the same tuple `list_messages` ascends on, so the
            # two agree about ordering within a single transaction's writes.
            .order_by(
                ConversationMessage.created_at.desc(),
                ConversationMessage.role.desc(),
            )
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(reversed(result.scalars().all()))

    async def find_turn_by_client_id(
        self,
        conversation_id: uuid.UUID,
        owner_id: uuid.UUID,
        client_message_id: str,
    ) -> Sequence[ConversationMessage]:
        """Both messages of an already-recorded submission, oldest first.

        This is the idempotency read: a retried POST with the same key must
        return the turn that already exists rather than asking the workflow
        the same question twice.
        """
        stmt = (
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.owner_id == owner_id,
                ConversationMessage.client_message_id == client_message_id,
            )
            .order_by(ConversationMessage.created_at, ConversationMessage.role)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    # ---------------------------------------------------------------- writes

    async def create(self, *, owner_id: uuid.UUID, title: str) -> Conversation:
        conversation = Conversation(owner_id=owner_id, title=title)
        self._session.add(conversation)
        await self._session.flush()
        return conversation

    async def add_message(
        self,
        *,
        conversation: Conversation,
        role: MessageRole,
        content: str,
        intent: str | None = None,
        status: str | None = None,
        payload: dict[str, Any] | None = None,
        client_message_id: str | None = None,
        latency_ms: int | None = None,
    ) -> ConversationMessage:
        """Append one turn.

        `owner_id` is copied from the conversation rather than accepted as an
        argument: there is no code path that could supply a different one, and
        the composite foreign key would reject it anyway.
        """
        message = ConversationMessage(
            conversation_id=conversation.id,
            owner_id=conversation.owner_id,
            role=role,
            content=content,
            intent=intent,
            status=status,
            payload=payload,
            client_message_id=client_message_id,
            latency_ms=latency_ms,
        )
        self._session.add(message)
        await self._session.flush()
        return message

    async def rename(self, conversation: Conversation, title: str) -> Conversation:
        conversation.title = title
        await self._session.flush()
        return conversation

    async def set_archived(self, conversation: Conversation, *, archived: bool) -> Conversation:
        """Archive or restore. Idempotent in both directions.

        Re-archiving keeps the original timestamp — it records when the thread
        was first put away, and a second call is not a new event.
        """
        if archived and conversation.archived_at is None:
            conversation.archived_at = datetime.now(UTC)
        elif not archived:
            conversation.archived_at = None
        await self._session.flush()
        return conversation

    async def touch(self, conversation: Conversation) -> None:
        """Move a thread to the top of the sidebar after a new turn.

        `onupdate` only fires when a column actually changes, and appending a
        message changes nothing on the parent row, so the timestamp is set
        here explicitly.
        """
        conversation.updated_at = datetime.now(UTC)
        await self._session.flush()

    async def delete(self, conversation: Conversation) -> None:
        """Hard delete, cascading to the messages.

        Archiving is the default lifecycle; this exists because a user who
        asks for their history to be destroyed is entitled to that, and a
        soft-deleted row would not honour the request.
        """
        await self._session.delete(conversation)
        await self._session.flush()
