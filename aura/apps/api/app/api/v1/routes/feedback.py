"""Feedback endpoints.

Every route resolves the tenant from `CurrentUser` and passes it to a
repository method that requires it. A message belonging to someone else
returns 404, never 403 — existence must not leak, and a probing client must
not be able to tell "not yours" from "never existed".

## Ownership is checked twice, deliberately

The route looks the message up scoped to the verified subject, and the
database enforces the same thing structurally through a composite foreign key
to `(conversation_messages.id, owner_id)`. The redundancy is the point: the
predicate gives a clean 404, and the constraint means that if the predicate
were ever wrong the write would still fail rather than land on another
tenant's message.

## The comment box is screened before it is stored

`comment` is the only free-text field in the product, which makes it where
someone pastes an OTP "so you can check my account". It is run through
`find_credentials` **before the row is written** — not before logging, which
would be the wrong boundary, and not after, which would mean the credential
was already at rest. A comment carrying one is refused with a message
explaining why, and the credential is never echoed back.

## Duplicate submissions

Submitting twice updates one row rather than inserting beside it. The unique
constraint on `(message_id, owner_id)` is what guarantees that, so a client
retry storm cannot produce a queue an operator then has to de-duplicate.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, ValidationError
from app.core.logging import get_logger
from app.db.models import AnswerFeedback
from app.dependencies.auth import AdminUser, CurrentUser
from app.dependencies.db import get_db_session
from app.repositories.feedback import FeedbackRepository
from app.schemas.feedback import (
    FeedbackAggregate,
    FeedbackRead,
    FeedbackReasonCounts,
    FeedbackWrite,
)
from app.services.answers.credentials import find_credentials

logger = get_logger(__name__)
router = APIRouter(tags=["feedback"])

#: Widest window the aggregate endpoint will scan. An unbounded aggregate over
#: a table that grows with every answer is the query that gets slower every
#: week; the request asks explicitly for bounded retention and no expensive
#: query on refresh.
MAX_WINDOW_DAYS = 365


def _cited_source_versions(payload: dict[str, Any] | None) -> list[str] | None:
    """Source-version ids the judged answer cited.

    Read out of the stored payload rather than re-derived from live retrieval,
    because the question feedback answers is "which version was wrong" — and
    the live answer may already cite a newer one.

    Defensive about shape: the payload is a stored projection that an older
    build may have written differently, and feedback must not fail to record
    because a citation field moved.
    """
    if not isinstance(payload, dict):
        return None

    found: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            value = node.get("source_version_id")
            if isinstance(value, str) and value not in found:
                found.append(value)
            for child in node.values():
                _walk(child)
        elif isinstance(node, list):
            for child in node:
                _walk(child)

    _walk(payload)
    return found or None


def _answer_language(payload: dict[str, Any] | None) -> str | None:
    """The language the answer was written in, read from the stored payload.

    The payload is the full assistant response projection, and the language
    lives on the nested answer, not at the top level. Reading the top level
    first was a defect: it silently recorded `null` for every piece of
    feedback ever submitted, which made "are Hindi answers rated worse than
    English ones" unanswerable. Found by running the widget against the real
    API in Request X, not by a test, so there is one now --
    `TestAnswerLanguageIsRecorded`.

    The top level is still consulted as a fallback, because an older build may
    have stored a flatter shape and feedback must not fail to record over it.
    """
    if not isinstance(payload, dict):
        return None

    answer = payload.get("answer")
    if isinstance(answer, dict):
        nested = answer.get("language")
        if isinstance(nested, str):
            return nested

    value = payload.get("language")
    return value if isinstance(value, str) else None


def _to_read(row: AnswerFeedback) -> FeedbackRead:
    return FeedbackRead(
        id=row.id,
        message_id=row.message_id,
        conversation_id=row.conversation_id,
        rating=row.rating,
        reason=row.reason,
        comment=row.comment,
        answer_status=row.answer_status,
        answer_intent=row.answer_intent,
        answer_language=row.answer_language,
        cited_source_version_ids=row.cited_source_version_ids,
        withdrawn_at=row.withdrawn_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.put(
    "/messages/{message_id}/feedback",
    response_model=FeedbackRead,
    summary="Submit or revise feedback on an answer",
)
async def submit_feedback(
    message_id: uuid.UUID,
    body: FeedbackWrite,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    response: Response,
) -> FeedbackRead:
    """Record this tenant's verdict on one assistant message.

    PUT rather than POST because the operation is idempotent by design: one
    verdict per tenant per message, and submitting again replaces it. A client
    that retries cannot create a second record.
    """
    repo = FeedbackRepository(session)

    message = await repo.assistant_message_for_owner(message_id, user.id)
    if message is None:
        # Covers "not yours", "does not exist" and "is your own question".
        # Indistinguishable on purpose.
        raise NotFoundError("Answer not found.")

    comment = body.comment.strip() if body.comment else None
    if comment:
        findings = find_credentials(comment)
        if findings:
            # Refused before the row is written. The credential itself is
            # never echoed back and never reaches the log — only the kinds.
            logger.warning(
                "feedback_credential_refused",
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
        owner_id=user.id,
        rating=body.rating,
        reason=body.reason,
        comment=comment,
        answer_status=message.status,
        answer_intent=message.intent,
        answer_language=_answer_language(message.payload),
        cited_source_version_ids=_cited_source_versions(message.payload),
    )
    await session.commit()

    logger.info(
        "feedback_recorded",
        # Shapes only. Never the comment, never the question.
        rating=row.rating.value,
        reason=row.reason.value if row.reason else None,
        answer_status=row.answer_status,
        created=created,
        has_comment=comment is not None,
    )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return _to_read(row)


@router.get(
    "/messages/{message_id}/feedback",
    response_model=FeedbackRead,
    summary="Read your own feedback on an answer",
)
async def get_feedback(
    message_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FeedbackRead:
    repo = FeedbackRepository(session)
    row = await repo.get_for_owner(message_id, user.id)
    if row is None:
        raise NotFoundError("No feedback recorded for this answer.")
    return _to_read(row)


@router.delete(
    "/messages/{message_id}/feedback",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Withdraw feedback on an answer",
)
async def withdraw_feedback(
    message_id: uuid.UUID,
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Stop a verdict counting, without erasing that it was given.

    A withdrawal is a soft state rather than a row delete: feedback is
    evidence about how the product behaved on a date, and an operator
    reviewing a regression should still be able to see that something was
    reported and then taken back.
    """
    repo = FeedbackRepository(session)
    row = await repo.withdraw(message_id, user.id)
    if row is None:
        raise NotFoundError("No feedback recorded for this answer.")
    await session.commit()
    logger.info("feedback_withdrawn", rating=row.rating.value)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/feedback/summary",
    response_model=FeedbackAggregate,
    summary="Aggregate of your own feedback",
)
async def my_feedback_summary(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    days: Annotated[int, Query(ge=1, le=MAX_WINDOW_DAYS)] = 30,
) -> FeedbackAggregate:
    """This tenant's own counts. Scoped by `owner_id` in SQL."""
    repo = FeedbackRepository(session)
    data = await repo.aggregate(owner_id=user.id, since=datetime.now(UTC) - timedelta(days=days))
    return _to_aggregate(data)


@router.get(
    "/admin/feedback/summary",
    response_model=FeedbackAggregate,
    summary="Aggregate feedback across tenants (admin)",
)
async def admin_feedback_summary(
    admin: AdminUser,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    days: Annotated[int, Query(ge=1, le=MAX_WINDOW_DAYS)] = 30,
) -> FeedbackAggregate:
    """Counts across every tenant.

    This deliberately crosses tenants, like the source review queue does, and
    for the same reason: recurring problems are what an operator needs to see
    and they do not respect tenant lines.

    What makes it safe is that **everything returned is a count**. No question
    text, no comment, no conversation id and no user identity crosses into
    this response, so there is nothing here that one tenant could learn about
    another.
    """
    repo = FeedbackRepository(session)
    data = await repo.aggregate(owner_id=None, since=datetime.now(UTC) - timedelta(days=days))
    logger.info("admin_feedback_summary_read", admin_user_id=str(admin.id), days=days)
    return _to_aggregate(data)


def _to_aggregate(data: dict[str, Any]) -> FeedbackAggregate:
    reasons = data["by_reason"]
    return FeedbackAggregate(
        since=data["since"],
        total=data["total"],
        helpful=data["helpful"],
        not_helpful=data["not_helpful"],
        helpful_rate=data["helpful_rate"],
        by_reason=FeedbackReasonCounts(**reasons),
    )
