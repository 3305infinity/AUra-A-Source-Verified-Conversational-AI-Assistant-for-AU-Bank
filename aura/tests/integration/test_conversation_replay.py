"""A stored answer is re-checked before it is shown again.

The defect this file exists for
-------------------------------

`test_corpus_isolation.py` proved submission mode stops the fictional sample
fee schedule being *retrieved*. The demo transcript kept showing it anyway:
`Example Everyday Savings`, `4,321 sample-rupees`, a source called
`SAMPLE-NOT-AU-BANK-fee-schedule.md`, rendered as a completed, answered card
with a full Sources panel.

Asking the question fresh abstained. Reopening the thread did not, because
replay read a snapshot of what was said and never asked whether it was still
true. The retrieval fix was real and it was also not enough: a filter on the
read path leaves every answer written before it was switched on standing.

So these tests load a corpus, let the assistant answer out of it for real,
store the answer the way a turn is stored, and then take the evidence away.
The question under test is what the transcript says afterwards.

Nothing here measures AU Bank. Every document is synthetic and describes a
fictional institution.
"""

from __future__ import annotations

import uuid

import pytest

from app.core.config import CorpusMode
from app.db.models import ApprovalStatus, MessageRole, Source
from app.repositories.conversations import ConversationRepository
from app.schemas.conversation import EvidenceStatus
from app.services.answers.base import Language
from app.services.answers.messages import MessageKey, for_language
from app.services.assistant.service import AssistantRequest, AssistantService
from app.services.conversations.projections import message_to_read, stored_response
from app.services.conversations.revalidation import (
    cited_chunk_ids,
    revalidate_messages,
    visible_chunk_ids,
)
from tests.conftest import requires_db
from tests.fixtures.loader import load_synthetic_corpus
from tests.integration.test_corpus_isolation import (
    AUTHORISED_SOURCE,
    UNAPPROVED_UPLOAD,
)

pytestmark = [requires_db]

#: The question the demo was asked. Kept verbatim rather than paraphrased so
#: that a reader comparing this file with the reported transcript is looking
#: at the same string.
DEMO_QUESTION = "What are the fees and charges?"


@pytest.fixture
def answerable_settings(test_settings):  # type: ignore[no-untyped-def]
    """Settings whose dense floor does not abstain before the layer under test.

    Same reasoning as the identically named fixture in
    `test_corpus_isolation.py`: the fake embedding provider hashes text, so
    its similarities are arbitrary. Without this, a test meant to prove an
    answer *was* produced and *then* withheld would pass by never producing
    one, which proves nothing. Tenant, approval and corpus filtering are
    untouched.
    """
    return test_settings.model_copy(
        update={
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
            "answer_provider": "extractive",
        }
    )


async def _answer_in_development(session, settings, owner_id: uuid.UUID, question: str):  # type: ignore[no-untyped-def]
    """Produce a real grounded answer, the way a turn produces one.

    Development mode on purpose: this stands in for the answer that was
    written *before* submission mode existed. Constructing an
    `AssistantResponse` by hand would test a shape I invented rather than the
    one the service actually stores.
    """
    # Deferred for the same import-cycle reason `turns.py` defers it.
    from app.api.v1.routes.assistant import _result_to_response

    service = AssistantService(
        session, settings.model_copy(update={"corpus_mode": CorpusMode.development})
    )
    result = await service.run(AssistantRequest(question=question), owner_id=owner_id)
    return _result_to_response(question, result)


async def _store_turn(session, owner_id: uuid.UUID, response):  # type: ignore[no-untyped-def]
    """Write a question and its answer as a stored conversation turn."""
    repo = ConversationRepository(session)
    conversation = await repo.create(owner_id=owner_id, title="Fees")
    user_message = await repo.add_message(
        conversation=conversation,
        role=MessageRole.USER,
        content=response.question,
    )
    assistant_message = await repo.add_message(
        conversation=conversation,
        role=MessageRole.ASSISTANT,
        content=response.message,
        intent=response.intent.value,
        status=response.status.value,
        payload=response.model_dump(mode="json"),
    )
    await session.flush()
    return [message_to_read(user_message), message_to_read(assistant_message)]


# --------------------------------------------------------------------------- #
# The reported defect, end to end
# --------------------------------------------------------------------------- #


class TestTheDemoTranscriptStopsReplayingTheSample:
    """`What are the fees and charges?` — asked once, reopened later."""

    async def test_an_answer_from_an_unapproved_upload_is_stored_and_then_withheld(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_withheld_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        response = await _answer_in_development(
            db_session, answerable_settings, corpus.owner.id, DEMO_QUESTION
        )
        # The test is only meaningful if the sample really did produce a
        # grounded, cited answer. If this ever stops holding, the assertions
        # below would pass against nothing.
        assert response.answer is not None
        assert response.answer.claims
        assert cited_chunk_ids(response)

        stored = await _store_turn(db_session, corpus.owner.id, response)

        replayed = await revalidate_messages(
            db_session, corpus.owner.id, stored, CorpusMode.submission
        )
        assistant = replayed[1]

        assert assistant.evidence_status is EvidenceStatus.WITHHELD
        assert assistant.response is None
        assert assistant.withheld_claims == len(response.answer.claims)

    async def test_the_withheld_turn_carries_a_notice_not_the_old_prose(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        # `content` is what a client renders when `response` is null. Leaving
        # the old text there would withhold the card and replay the sentences
        # anyway, which is the whole defect in a smaller box.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_notice_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        response = await _answer_in_development(
            db_session, answerable_settings, corpus.owner.id, DEMO_QUESTION
        )
        stored = await _store_turn(db_session, corpus.owner.id, response)

        replayed = await revalidate_messages(
            db_session, corpus.owner.id, stored, CorpusMode.submission
        )
        content = replayed[1].content

        assert content == for_language(MessageKey.EVIDENCE_WITHDRAWN, Language.ENGLISH)
        assert "sample-rupees" not in content
        assert "Example Bank" not in content

    async def test_the_question_survives_the_answer_being_withheld(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        # Request AD §B: historical messages are not deleted without approval.
        # The user turn is untouched and the thread keeps its length.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_question_kept_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        response = await _answer_in_development(
            db_session, answerable_settings, corpus.owner.id, DEMO_QUESTION
        )
        stored = await _store_turn(db_session, corpus.owner.id, response)

        replayed = await revalidate_messages(
            db_session, corpus.owner.id, stored, CorpusMode.submission
        )

        assert len(replayed) == 2
        assert replayed[0].role is MessageRole.USER
        assert replayed[0].content == DEMO_QUESTION
        assert replayed[0].evidence_status is EvidenceStatus.NOT_APPLICABLE

    async def test_nothing_is_deleted_from_the_database(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        # Withholding is a read-time decision. The stored row still holds the
        # original prose and payload, so restoring the source restores the
        # transcript -- and so the record of what AUra actually said survives,
        # which is the point of keeping a banking transcript at all.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_rows_intact_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        response = await _answer_in_development(
            db_session, answerable_settings, corpus.owner.id, DEMO_QUESTION
        )
        repo = ConversationRepository(db_session)
        conversation = await repo.create(owner_id=corpus.owner.id, title="Fees")
        assistant_message = await repo.add_message(
            conversation=conversation,
            role=MessageRole.ASSISTANT,
            content=response.message,
            intent=response.intent.value,
            status=response.status.value,
            payload=response.model_dump(mode="json"),
        )
        await db_session.flush()

        await revalidate_messages(
            db_session,
            corpus.owner.id,
            [message_to_read(assistant_message)],
            CorpusMode.submission,
        )
        await db_session.refresh(assistant_message)

        assert assistant_message.content == response.message
        assert assistant_message.payload is not None
        assert assistant_message.payload["answer"]["claims"]

    async def test_development_mode_still_replays_it(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        # The control. A developer who uploaded a file and asked about it must
        # still see their own transcript, or this check has replaced one wrong
        # behaviour with another.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_dev_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        response = await _answer_in_development(
            db_session, answerable_settings, corpus.owner.id, DEMO_QUESTION
        )
        stored = await _store_turn(db_session, corpus.owner.id, response)

        replayed = await revalidate_messages(
            db_session, corpus.owner.id, stored, CorpusMode.development
        )
        assistant = replayed[1]

        assert assistant.evidence_status is EvidenceStatus.SUPPORTED
        assert assistant.response is not None
        assert assistant.response.answer is not None
        assert len(assistant.response.answer.claims) == len(response.answer.claims)
        assert assistant.content == response.message


class TestAnAuthorisedAnswerIsNotDisturbed:
    """The check must not withhold the answers it exists to protect."""

    async def test_an_approved_source_replays_unchanged_in_submission_mode(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_approved_owner",
            documents=(AUTHORISED_SOURCE,),
        )
        response = await _answer_in_development(
            db_session, answerable_settings, corpus.owner.id, "annual maintenance fee"
        )
        assert response.answer is not None and response.answer.claims

        stored = await _store_turn(db_session, corpus.owner.id, response)
        replayed = await revalidate_messages(
            db_session, corpus.owner.id, stored, CorpusMode.submission
        )
        assistant = replayed[1]

        assert assistant.evidence_status is EvidenceStatus.SUPPORTED
        assert assistant.withheld_claims == 0
        assert assistant.response is not None
        assert assistant.response.answer is not None
        assert len(assistant.response.answer.claims) == len(response.answer.claims)

    async def test_withdrawing_approval_withholds_a_previously_fine_answer(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        # The case that is not about synthetic fixtures at all: a real source
        # whose approval an operator revokes. The answer was correct when it
        # was given and must stop being presented as current.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_revoked_owner",
            documents=(AUTHORISED_SOURCE,),
        )
        response = await _answer_in_development(
            db_session, answerable_settings, corpus.owner.id, "annual maintenance fee"
        )
        stored = await _store_turn(db_session, corpus.owner.id, response)

        before = await revalidate_messages(
            db_session, corpus.owner.id, stored, CorpusMode.submission
        )
        assert before[1].evidence_status is EvidenceStatus.SUPPORTED

        source = await db_session.get(Source, corpus.source_ids[AUTHORISED_SOURCE.key])
        source.approval_status = ApprovalStatus.REJECTED
        await db_session.flush()

        after = await revalidate_messages(
            db_session, corpus.owner.id, stored, CorpusMode.submission
        )

        assert after[1].evidence_status is EvidenceStatus.WITHHELD
        assert after[1].response is None


# --------------------------------------------------------------------------- #
# The turn whose payload cannot be read back
# --------------------------------------------------------------------------- #


class TestAPayloadThatNoLongerParses:
    """The second half of the defect, and the one that actually shipped.

    `stored_response` degrades a payload it cannot parse to `None` so one
    schema change does not cost a whole thread. The transcript then renders
    `content` -- and that fallback is the only path with no evidence check on
    it. Adding two *required* fields to `CitationRead` made 124 of 129 stored
    turns unparseable in a single step, so answers submission mode had already
    withdrawn came straight back as plain prose under a `completed` label.
    """

    async def test_an_old_citation_without_the_newest_fields_still_parses(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        # The root-cause fix. If this regresses, every assertion about
        # withholding below starts passing for the wrong reason -- the turn
        # would be withheld as unreadable rather than as unauthorised.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_old_payload_owner",
            documents=(AUTHORISED_SOURCE,),
        )
        response = await _answer_in_development(
            db_session, answerable_settings, corpus.owner.id, "annual maintenance fee"
        )
        payload = response.model_dump(mode="json")
        for citation in payload["answer"]["claims"][0]["citations"]:
            del citation["document_filename"]
            del citation["indexed_at"]

        parsed = stored_response(payload)

        assert parsed is not None
        assert parsed.answer is not None
        assert parsed.answer.claims
        assert parsed.answer.claims[0].citations[0].document_filename is None
        assert parsed.answer.claims[0].citations[0].indexed_at is None

    async def test_an_unreadable_payload_is_withheld_in_submission_mode(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_unreadable_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        repo = ConversationRepository(db_session)
        conversation = await repo.create(owner_id=corpus.owner.id, title="Fees")
        message = await repo.add_message(
            conversation=conversation,
            role=MessageRole.ASSISTANT,
            content=("| Annual maintenance, Example Classic debit card | 123 " "sample-rupees |"),
            intent="faq",
            status="completed",
            # Written by a build whose response shape has since moved on.
            payload={"message": "from an older build"},
        )
        await db_session.flush()

        replayed = await revalidate_messages(
            db_session,
            corpus.owner.id,
            [message_to_read(message)],
            CorpusMode.submission,
        )

        assert replayed[0].evidence_status is EvidenceStatus.WITHHELD
        assert replayed[0].response is None
        # The exact string from the demo transcript. Its absence is the test.
        assert "sample-rupees" not in replayed[0].content
        assert replayed[0].content == for_language(MessageKey.EVIDENCE_WITHDRAWN, Language.ENGLISH)

    async def test_development_mode_still_shows_the_prose(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        # Losing the fallback entirely would turn schema drift back into data
        # loss, which is what it exists to prevent. A developer reading their
        # own history is not the risk this control addresses.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_unreadable_dev_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        repo = ConversationRepository(db_session)
        conversation = await repo.create(owner_id=corpus.owner.id, title="Fees")
        message = await repo.add_message(
            conversation=conversation,
            role=MessageRole.ASSISTANT,
            content="The prose the user was actually shown.",
            intent="faq",
            status="completed",
            payload={"message": "from an older build"},
        )
        await db_session.flush()

        replayed = await revalidate_messages(
            db_session,
            corpus.owner.id,
            [message_to_read(message)],
            CorpusMode.development,
        )

        assert replayed[0].content == "The prose the user was actually shown."
        assert replayed[0].evidence_status is EvidenceStatus.NOT_APPLICABLE

    async def test_a_user_turn_is_never_withheld_for_having_no_payload(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        # Every user turn has a null payload by construction. A rule phrased
        # as "no readable response means withheld" that forgot the role check
        # would erase the questions along with the answers.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_user_turn_owner",
            documents=(AUTHORISED_SOURCE,),
        )
        repo = ConversationRepository(db_session)
        conversation = await repo.create(owner_id=corpus.owner.id, title="Fees")
        message = await repo.add_message(
            conversation=conversation,
            role=MessageRole.USER,
            content=DEMO_QUESTION,
        )
        await db_session.flush()

        replayed = await revalidate_messages(
            db_session,
            corpus.owner.id,
            [message_to_read(message)],
            CorpusMode.submission,
        )

        assert replayed[0].content == DEMO_QUESTION
        assert replayed[0].evidence_status is EvidenceStatus.NOT_APPLICABLE


# --------------------------------------------------------------------------- #
# The visibility query itself
# --------------------------------------------------------------------------- #


class TestVisibilityUsesTheSameRuleAsRetrieval:
    async def test_an_unapproved_upload_is_invisible_in_submission_mode(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_visibility_owner",
            documents=(UNAPPROVED_UPLOAD,),
        )
        ids = set(corpus.chunk_ids.values())

        assert (
            await visible_chunk_ids(db_session, corpus.owner.id, ids, CorpusMode.development) == ids
        )
        assert (
            await visible_chunk_ids(db_session, corpus.owner.id, ids, CorpusMode.submission)
            == set()
        )

    async def test_another_tenant_cannot_revalidate_against_this_corpus(
        self, db_session, answerable_settings
    ):  # type: ignore[no-untyped-def]
        # The check is owner-scoped. If it were not, a stored answer could be
        # kept alive by a chunk belonging to somebody else -- a tenant-
        # isolation hole dressed up as a freshness check.
        mine = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_tenant_a",
            documents=(AUTHORISED_SOURCE,),
        )
        theirs = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_tenant_b",
            documents=(AUTHORISED_SOURCE,),
        )

        visible = await visible_chunk_ids(
            db_session,
            theirs.owner.id,
            set(mine.chunk_ids.values()),
            CorpusMode.submission,
        )

        assert visible == set()

    async def test_an_unknown_chunk_id_is_simply_not_visible(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        # A citation pointing at a deleted chunk must withhold, not raise.
        corpus = await load_synthetic_corpus(
            db_session,
            answerable_settings,
            subject="replay_unknown_chunk_owner",
            documents=(AUTHORISED_SOURCE,),
        )
        visible = await visible_chunk_ids(
            db_session, corpus.owner.id, {uuid.uuid4()}, CorpusMode.submission
        )

        assert visible == set()

    async def test_no_citations_means_no_query(self, db_session, answerable_settings):  # type: ignore[no-untyped-def]
        assert (
            await visible_chunk_ids(db_session, uuid.uuid4(), set(), CorpusMode.submission) == set()
        )
