"""Feedback repository.

Same rule as every other repository here: `owner_id` is a required argument on
every method and is applied as a WHERE predicate, and there is deliberately no
accessor that fetches a row by id alone.

The database backs it up independently. `answer_feedback` points at
`conversation_messages(id, owner_id)` with a composite foreign key, so feedback
cannot be attached to another tenant's message even if a predicate here were
wrong — the write fails in PostgreSQL rather than succeeding against someone
else's row.

The one method that crosses tenants is `aggregate_all`, and it is only ever
called from an admin route. It returns **counts**, never rows: an aggregate is
the shape of the question an operator actually has ("which reasons are
spiking"), and it cannot leak one tenant's question text to another.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    AnswerFeedback,
    ConversationMessage,
    FeedbackRating,
    FeedbackReason,
    MessageRole,
)


class FeedbackRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ----------------------------------------------------------------- reads

    async def get_for_owner(
        self, message_id: uuid.UUID, owner_id: uuid.UUID
    ) -> AnswerFeedback | None:
        """Existing feedback on one message, scoped to its owner."""
        stmt = select(AnswerFeedback).where(
            AnswerFeedback.message_id == message_id,
            AnswerFeedback.owner_id == owner_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def assistant_message_for_owner(
        self, message_id: uuid.UUID, owner_id: uuid.UUID
    ) -> ConversationMessage | None:
        """The message being judged, if this tenant owns it and it is an answer.

        Feedback on a *user* turn is meaningless — the user wrote it — so the
        role filter is part of the lookup rather than a separate check. A
        caller gets None for "not yours", "does not exist" and "is your own
        question", and the route maps all three to 404 so none of them is
        distinguishable from outside.
        """
        stmt = select(ConversationMessage).where(
            ConversationMessage.id == message_id,
            ConversationMessage.owner_id == owner_id,
            ConversationMessage.role == MessageRole.ASSISTANT,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_owner(
        self,
        owner_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        include_withdrawn: bool = False,
    ) -> Sequence[AnswerFeedback]:
        stmt = select(AnswerFeedback).where(AnswerFeedback.owner_id == owner_id)
        if not include_withdrawn:
            stmt = stmt.where(AnswerFeedback.withdrawn_at.is_(None))
        stmt = stmt.order_by(AnswerFeedback.created_at.desc()).limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def count_for_owner(self, owner_id: uuid.UUID, *, include_withdrawn: bool = False) -> int:
        stmt = (
            select(func.count())
            .select_from(AnswerFeedback)
            .where(AnswerFeedback.owner_id == owner_id)
        )
        if not include_withdrawn:
            stmt = stmt.where(AnswerFeedback.withdrawn_at.is_(None))
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    # ------------------------------------------------------------- aggregates

    async def aggregate(
        self,
        *,
        owner_id: uuid.UUID | None = None,
        since: datetime | None = None,
    ) -> dict[str, object]:
        """Counts by rating and reason.

        `owner_id=None` crosses tenants and is reserved for admin routes.
        Everything returned is a count, so there is nothing here that could
        carry one tenant's content to another.

        `since` bounds the scan. A dashboard asking for "all time" on a table
        that grows per answer is the query that gets slower every week, so the
        route supplies a window and this method never defaults to unbounded.
        """
        if since is None:
            since = datetime.now(UTC) - timedelta(days=30)

        def _scoped(stmt):  # type: ignore[no-untyped-def]
            stmt = stmt.where(
                AnswerFeedback.withdrawn_at.is_(None),
                AnswerFeedback.created_at >= since,
            )
            if owner_id is not None:
                stmt = stmt.where(AnswerFeedback.owner_id == owner_id)
            return stmt

        rating_stmt = _scoped(
            select(AnswerFeedback.rating, func.count()).group_by(AnswerFeedback.rating)
        )
        rating_rows = (await self._session.execute(rating_stmt)).all()
        by_rating = {rating.value: int(count) for rating, count in rating_rows}

        reason_stmt = _scoped(
            select(AnswerFeedback.reason, func.count())
            .where(AnswerFeedback.reason.is_not(None))
            .group_by(AnswerFeedback.reason)
        )
        reason_rows = (await self._session.execute(reason_stmt)).all()
        by_reason = {reason.value: int(count) for reason, count in reason_rows if reason}

        helpful = by_rating.get(FeedbackRating.HELPFUL.value, 0)
        not_helpful = by_rating.get(FeedbackRating.NOT_HELPFUL.value, 0)
        total = helpful + not_helpful

        return {
            "since": since,
            "total": total,
            "helpful": helpful,
            "not_helpful": not_helpful,
            # Explicitly None rather than 0.0 when there is nothing to divide:
            # a dashboard showing "0% helpful" for an empty window reads as a
            # catastrophe rather than as an absence of data.
            "helpful_rate": (helpful / total) if total else None,
            "by_reason": {
                reason.value: by_reason.get(reason.value, 0) for reason in FeedbackReason
            },
        }

    # ---------------------------------------------------------------- writes

    async def upsert(
        self,
        *,
        message_id: uuid.UUID,
        conversation_id: uuid.UUID,
        owner_id: uuid.UUID,
        rating: FeedbackRating,
        reason: FeedbackReason | None,
        comment: str | None,
        answer_status: str | None,
        answer_intent: str | None,
        answer_language: str | None,
        cited_source_version_ids: list[str] | None,
    ) -> tuple[AnswerFeedback, bool]:
        """Record or replace this tenant's verdict. Returns `(row, created)`.

        Upsert rather than insert is the duplicate guard. A client that
        retries a submission — or a user who changes their mind — updates one
        row instead of accumulating a pile the admin queue would then have to
        de-duplicate. It is also what makes correction and un-withdrawal work
        without a second endpoint.
        """
        existing = await self.get_for_owner(message_id, owner_id)
        if existing is not None:
            existing.rating = rating
            existing.reason = reason
            existing.comment = comment
            existing.answer_status = answer_status
            existing.answer_intent = answer_intent
            existing.answer_language = answer_language
            existing.cited_source_version_ids = cited_source_version_ids
            # Re-submitting after a withdrawal reinstates the feedback. The
            # alternative — silently keeping it withdrawn — makes the button
            # look broken.
            existing.withdrawn_at = None
            await self._session.flush()
            # `updated_at` carries `onupdate=func.now()`, so after an UPDATE
            # its value lives in the database and the attribute is expired.
            # Reading it later — in the route, after commit — would trigger a
            # lazy refresh from a synchronous context and raise
            # `MissingGreenlet`. Fetching it here keeps that I/O inside the
            # async call that caused it.
            await self._session.refresh(existing)
            return existing, False

        row = AnswerFeedback(
            message_id=message_id,
            conversation_id=conversation_id,
            owner_id=owner_id,
            rating=rating,
            reason=reason,
            comment=comment,
            answer_status=answer_status,
            answer_intent=answer_intent,
            answer_language=answer_language,
            cited_source_version_ids=cited_source_version_ids,
        )
        self._session.add(row)
        await self._session.flush()
        # Same reason as the update branch: the timestamps are server-side.
        await self._session.refresh(row)
        return row, True

    async def withdraw(self, message_id: uuid.UUID, owner_id: uuid.UUID) -> AnswerFeedback | None:
        """Stop a verdict counting, without erasing that it was given."""
        existing = await self.get_for_owner(message_id, owner_id)
        if existing is None:
            return None
        existing.withdrawn_at = datetime.now(UTC)
        await self._session.flush()
        await self._session.refresh(existing)
        return existing
