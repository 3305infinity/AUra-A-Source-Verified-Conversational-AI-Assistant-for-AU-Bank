"""ORM rows to API models, field by field.

Never `model_validate` on an ORM object. Every projection here lists its
fields explicitly so that a column added to the database later cannot appear
in an API response by accident — which is how internal ids, ownership columns
and soft-delete timestamps leak into public payloads.

Extracted from `routes/conversations.py` so the first-party route and the
public widget route render a stored turn identically. Two renderers would
eventually disagree, and the widget's would be the one nobody looked at.
"""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.db.models import Conversation, ConversationMessage
from app.schemas.assistant import AssistantResponse
from app.schemas.conversation import ConversationMessageRead, ConversationRead

logger = get_logger(__name__)

__all__ = ["conversation_to_read", "message_to_read", "stored_response"]


def conversation_to_read(conversation: Conversation, message_count: int) -> ConversationRead:
    return ConversationRead(
        id=conversation.id,
        title=conversation.title,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        archived_at=conversation.archived_at,
        message_count=message_count,
    )


def stored_response(payload: dict[str, Any] | None) -> AssistantResponse | None:
    """Revalidate a stored payload against the current response shape.

    A payload written by an older build may no longer parse. Returning `None`
    is the honest outcome: the message's `content` still carries the prose, so
    the transcript degrades to plain text rather than failing the whole
    request or, worse, rendering a half-populated card.
    """
    if payload is None:
        return None
    try:
        return AssistantResponse.model_validate(payload)
    except Exception as exc:
        # Type only. A validation message quotes the offending value, and that
        # value is retrieved document text (SEC-10).
        logger.warning("conversation_payload_unreadable", error=type(exc).__name__)
        return None


def message_to_read(message: ConversationMessage) -> ConversationMessageRead:
    return ConversationMessageRead(
        id=message.id,
        role=message.role,
        content=message.content,
        created_at=message.created_at,
        intent=message.intent,
        status=message.status,
        response=stored_response(message.payload),
    )
