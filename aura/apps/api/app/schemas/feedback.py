"""Feedback request and response schemas.

Same contract as every other route: there is no `owner_id` field anywhere in
this module, and `extra="forbid"` turns an attempt to send one into a 422.
Tenant identity comes from the verified token and nowhere else. The message
being judged is identified in the path, and ownership of it is checked against
that verified identity before anything is written.

## The comment box

`comment` is the one free-text field a user can write into a banking product
here, which makes it the place someone pastes an OTP "so you can check my
account". It is therefore:

* bounded at 1000 characters, by this schema and by a CHECK constraint;
* screened for credentials **in the route, before the row is written**, not
  after — see `routes/feedback.py`.

## What feedback is not

Nothing submitted here becomes evidence, corpus content or training data. A
user marking a wrong answer "helpful" does not make it true, and a comment
saying "the fee is actually 250" has not published a rate. The only consumer
is a human reading an operator queue.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import Field

from app.db.models import FeedbackRating, FeedbackReason
from app.schemas.common import AuraModel

#: Matches `ck_answer_feedback_comment_length`. The database bound is the real
#: one; this makes the rejection a 422 naming the field rather than a 500 from
#: a constraint violation.
MAX_COMMENT_LENGTH = 1000


class FeedbackWrite(AuraModel):
    """Submit or revise a verdict on one assistant message."""

    rating: FeedbackRating
    #: Optional, and only meaningful alongside `not_helpful`. Not enforced as
    #: a cross-field rule: a user who marks an answer helpful *and* picks
    #: "missing information" is telling us something coherent, and rejecting
    #: that combination would lose it.
    reason: FeedbackReason | None = None
    comment: Annotated[str | None, Field(default=None, max_length=MAX_COMMENT_LENGTH)] = None


class FeedbackRead(AuraModel):
    """A stored verdict.

    `comment` is returned to its author — it is their own text — but never
    appears in any admin aggregate, which deals only in counts.
    """

    id: uuid.UUID
    message_id: uuid.UUID
    conversation_id: uuid.UUID
    rating: FeedbackRating
    reason: FeedbackReason | None
    comment: str | None
    #: What the answer looked like when it was judged, snapshotted at
    #: submission so a later re-crawl cannot retroactively change what the
    #: user was complaining about.
    answer_status: str | None
    answer_intent: str | None
    answer_language: str | None
    cited_source_version_ids: list[str] | None
    withdrawn_at: datetime | None
    created_at: datetime
    updated_at: datetime


class FeedbackReasonCounts(AuraModel):
    """Counts per reason. Every key is always present, including zeros.

    Omitting empty reasons would make a dashboard silently reshape itself
    between refreshes, and "no one reported wrong language" is a finding worth
    rendering.
    """

    incorrect_answer: int = 0
    missing_information: int = 0
    irrelevant_result: int = 0
    incorrect_citation: int = 0
    wrong_language: int = 0
    other: int = 0


class FeedbackAggregate(AuraModel):
    """Aggregate feedback over a bounded window.

    Counts only. There is no field here that could carry one tenant's question
    or comment text into another tenant's view, which is what makes the
    admin-scoped variant safe to compute across tenants.
    """

    #: Start of the window these counts cover. Always set, because an
    #: unbounded aggregate over a per-answer table is the query that gets
    #: slower every week.
    since: datetime
    total: int
    helpful: int
    not_helpful: int
    #: `None` when the window is empty. A literal 0.0 would render as "0%
    #: helpful", which reads as a catastrophe rather than as no data.
    helpful_rate: float | None
    by_reason: FeedbackReasonCounts
