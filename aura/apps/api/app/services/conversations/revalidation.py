"""Re-check a stored answer's evidence before replaying it.

The defect this exists for
--------------------------

Submission mode stopped the fictional sample fee schedule from being
*retrieved*. Reopening the conversation that had already quoted it served the
whole card back anyway — `answered`, green, with its claims, its citations and
its Sources panel — because replay reads a snapshot and never asks whether the
snapshot is still true.

So "What savings accounts do you offer?" still showed `Example Everyday
Savings` and `4,321 sample-rupees` after the retrieval fix. That transcript
was not a new answer. It was an old one being presented as a current one.

A stored answer is an assertion about the corpus at the moment it was written.
The corpus changes: approval is withdrawn, a source is deactivated, a version
is superseded, a deployment moves to submission mode. None of those rewrite
history, and none of them should — but each one means the answer can no longer
be shown as though it were still grounded.

What this does
--------------

Claim by claim, using the same `visible_chunk_predicate` retrieval uses, so
there is one definition of "authorised" and not two that drift:

* every cited chunk still visible -> the claim is replayed unchanged;
* any cited chunk gone -> the claim is withheld;
* no claims left -> the structured response is withheld entirely and the
  message carries an honest notice in the user's language.

**Nothing is deleted.** The row keeps its original `content` and `payload`;
this is a read-time decision, so restoring a source's approval restores the
transcript. Rewriting stored rows would destroy the record of what the
assistant actually said, which is the one thing a banking transcript is for.

A claim with no citations at all is withheld too. Not an oversight: an uncited
claim cannot be shown to rest on authorised evidence, which is the exact
property being checked.

Why the check is per request and not cached
-------------------------------------------

One query covers an entire transcript, so the cost is a single round trip per
page load. A cache here would reintroduce the bug one layer up: the whole
failure was a stale snapshot of corpus state being trusted.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import CorpusMode
from app.db.models import Chunk, MessageRole
from app.schemas.assistant import AssistantResponse
from app.schemas.conversation import ConversationMessageRead, EvidenceStatus
from app.services.answers.base import Language
from app.services.answers.messages import MessageKey, for_language
from app.services.retrieval.filters import join_visibility, visible_chunk_predicate

__all__ = [
    "RevalidatedResponse",
    "cited_chunk_ids",
    "revalidate_messages",
    "revalidate_response",
    "visible_chunk_ids",
]


@dataclass(frozen=True, slots=True)
class RevalidatedResponse:
    response: AssistantResponse | None
    status: EvidenceStatus
    withheld_claims: int


def cited_chunk_ids(response: AssistantResponse | None) -> set[uuid.UUID]:
    """Every chunk id a stored answer's claims rest on."""
    if response is None or response.answer is None:
        return set()
    return {citation.chunk_id for claim in response.answer.claims for citation in claim.citations}


async def visible_chunk_ids(
    session: AsyncSession,
    owner_id: uuid.UUID,
    chunk_ids: set[uuid.UUID],
    corpus_mode: CorpusMode,
) -> set[uuid.UUID]:
    """Which of these chunks this tenant may still retrieve.

    One query for the whole transcript rather than one per message: a long
    conversation would otherwise turn a page load into dozens of round trips,
    and the cost of the check is what decides whether it stays switched on.
    """
    if not chunk_ids:
        return set()

    statement = join_visibility(select(Chunk.id)).where(
        Chunk.id.in_(chunk_ids),
        visible_chunk_predicate(owner_id, corpus_mode),
    )
    rows = await session.execute(statement)
    return set(rows.scalars().all())


def revalidate_response(
    response: AssistantResponse | None,
    visible: set[uuid.UUID],
) -> RevalidatedResponse:
    """Drop claims whose evidence is gone; withhold the card if none survive."""
    if response is None or response.answer is None or not response.answer.claims:
        return RevalidatedResponse(response, EvidenceStatus.NOT_APPLICABLE, 0)

    claims = response.answer.claims
    kept = [
        claim
        for claim in claims
        if claim.citations and all(c.chunk_id in visible for c in claim.citations)
    ]
    withheld = len(claims) - len(kept)

    if not kept:
        # The whole response goes, not just its claims. An answer left with an
        # empty claim list still reports `state="answered"`, and every
        # component that checks the state rather than counting claims would
        # draw it as a successful answer — which is the mistake this module
        # exists to stop.
        return RevalidatedResponse(None, EvidenceStatus.WITHHELD, withheld)

    if not withheld:
        return RevalidatedResponse(response, EvidenceStatus.SUPPORTED, 0)

    # `model_copy` rather than mutation: the response was parsed from a stored
    # payload and nothing here owns it.
    answer = response.answer.model_copy(update={"claims": kept})
    return RevalidatedResponse(
        response.model_copy(update={"answer": answer}),
        EvidenceStatus.PARTIALLY_WITHHELD,
        withheld,
    )


def _has_no_readable_answer(message: ConversationMessageRead) -> bool:
    """An assistant turn whose structured response could not be read back.

    `stored_response` degrades a payload it cannot parse to `None` so that one
    schema change does not cost a whole thread. The transcript then falls
    through to `content`, which is the prose exactly as it was written — and
    that fallback is the only path with no evidence check on it.

    It is not a theoretical gap. Adding two *required* fields to
    `CitationRead` made 124 of 129 stored turns unparseable in one step, and
    answers submission mode had already withdrawn came straight back as plain
    text under a `completed` label. The schema defaults close that specific
    hole; this closes the shape of it, so the next required field added
    somewhere does not reopen it.

    Submission mode therefore treats an unreadable assistant turn as
    unverifiable rather than as prose worth replaying. Development mode keeps
    showing it: a developer reading their own history is not the risk, and
    losing the fallback entirely would turn schema drift back into data loss.
    """
    return message.role is MessageRole.ASSISTANT and message.response is None


def _withhold(
    message: ConversationMessageRead, fallback: Language, *, claims: int
) -> ConversationMessageRead:
    """Replace a turn's answer with the notice, keeping the row untouched."""
    # The notice takes the language of the answer it replaces, not the
    # caller's default: a reader who was answered in Hindi should be told in
    # Hindi why the answer is gone.
    answer = message.response.answer if message.response else None
    spoken = answer.language if answer is not None else fallback
    return message.model_copy(
        update={
            "response": None,
            "evidence_status": EvidenceStatus.WITHHELD,
            "withheld_claims": claims,
            "status": EvidenceStatus.WITHHELD.value,
            # `content` is the prose a client falls back to when `response` is
            # null, so leaving the old text here would replay the very
            # sentences being withheld. The stored column keeps them.
            "content": for_language(MessageKey.EVIDENCE_WITHDRAWN, spoken),
        }
    )


async def revalidate_messages(
    session: AsyncSession,
    owner_id: uuid.UUID,
    messages: list[ConversationMessageRead],
    corpus_mode: CorpusMode,
    language: Language = Language.ENGLISH,
) -> list[ConversationMessageRead]:
    """Re-check a whole transcript in one query.

    Returns new `ConversationMessageRead` objects; the inputs and the rows
    behind them are untouched.
    """
    cited: set[uuid.UUID] = set()
    for message in messages:
        cited |= cited_chunk_ids(message.response)

    strict = corpus_mode is CorpusMode.submission
    unverifiable = strict and any(_has_no_readable_answer(m) for m in messages)
    if not cited and not unverifiable:
        return messages

    visible = await visible_chunk_ids(session, owner_id, cited, corpus_mode)

    rendered: list[ConversationMessageRead] = []
    for message in messages:
        if strict and _has_no_readable_answer(message):
            rendered.append(_withhold(message, language, claims=0))
            continue

        verdict = revalidate_response(message.response, visible)
        if verdict.status is EvidenceStatus.NOT_APPLICABLE:
            rendered.append(message)
            continue

        update: dict[str, object] = {
            "response": verdict.response,
            "evidence_status": verdict.status,
            "withheld_claims": verdict.withheld_claims,
        }
        if verdict.status is EvidenceStatus.WITHHELD:
            rendered.append(_withhold(message, language, claims=verdict.withheld_claims))
            continue
        rendered.append(message.model_copy(update=update))

    return rendered
