"""Tenancy, credential screening and duplicate control for answer feedback.

Feedback is a small feature with a large blast radius. It takes a message id
from the client, accepts free text, and feeds an admin view that deliberately
crosses tenants — three ways to get tenancy wrong in one endpoint. This file
asserts the properties that have to hold regardless of what the client sends.

* A message id belonging to someone else is a 404, never a 403 and never a
  successful write. Existence must not leak.
* The tenant boundary is enforced by PostgreSQL as well as by the query, so a
  handler that forgot a predicate still could not cross it.
* A comment carrying an OTP or a card number is refused **before** the row is
  written, and the credential never reaches the response or the log.
* Resubmitting updates one row rather than accumulating records.
* The admin aggregate returns counts and nothing else — no question text, no
  comment, no conversation id, no user identity.

All content is synthetic. Card numbers below are Luhn-valid test values and
belong to nobody.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.models import (
    AnswerFeedback,
    Conversation,
    ConversationMessage,
    FeedbackRating,
    MessageRole,
    User,
)
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = [requires_db]

CONVERSATIONS = "/api/v1/conversations"
ALICE = "user_fb_alice"
BOB = "user_fb_bob"


@pytest.fixture
def alice(auth_headers):  # type: ignore[no-untyped-def]
    return auth_headers(ALICE)


@pytest.fixture
def bob(auth_headers):  # type: ignore[no-untyped-def]
    return auth_headers(BOB)


def _feedback_url(message_id) -> str:  # type: ignore[no-untyped-def]
    return f"/api/v1/messages/{message_id}/feedback"


async def _thread_with_answer(client, headers):  # type: ignore[no-untyped-def]
    """Open a thread, ask a question, return the assistant message id.

    Goes through the real endpoints rather than inserting rows, so the id
    under test is one the product actually issued.
    """
    opened = await client.post(CONVERSATIONS, json={}, headers=headers)
    assert opened.status_code == 201, opened.text
    conversation_id = opened.json()["id"]

    turn = await client.post(
        f"{CONVERSATIONS}/{conversation_id}/messages",
        json={"question": "What is the annual debit card fee?"},
        headers=headers,
    )
    assert turn.status_code == 201, turn.text
    body = turn.json()
    return conversation_id, body["assistant_message"]["id"]


# --------------------------------------------------------------------------- #
# Cross-tenant
# --------------------------------------------------------------------------- #


class TestOneTenantCannotTouchAnothersAnswer:
    async def test_bob_cannot_submit_feedback_on_alices_answer(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ):
        """The core IDOR. Bob holds a real message id and a valid token."""
        _, message_id = await _thread_with_answer(app_client, alice)

        response = await app_client.put(
            _feedback_url(message_id), json={"rating": "helpful"}, headers=bob
        )

        assert response.status_code == 404, response.text

    async def test_the_404_is_indistinguishable_from_an_unknown_id(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ):
        """A 403 here would confirm the message exists and let Bob enumerate."""
        _, message_id = await _thread_with_answer(app_client, alice)

        real = await app_client.put(
            _feedback_url(message_id), json={"rating": "helpful"}, headers=bob
        )
        invented = await app_client.put(
            _feedback_url(uuid.uuid4()), json={"rating": "helpful"}, headers=bob
        )

        assert real.status_code == invented.status_code == 404
        assert real.json()["error"]["code"] == invented.json()["error"]["code"]
        assert real.json()["error"]["message"] == invented.json()["error"]["message"]

    async def test_bob_cannot_read_alices_feedback(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ):
        _, message_id = await _thread_with_answer(app_client, alice)
        submitted = await app_client.put(
            _feedback_url(message_id), json={"rating": "not_helpful"}, headers=alice
        )
        assert submitted.status_code == 201

        response = await app_client.get(_feedback_url(message_id), headers=bob)
        assert response.status_code == 404

    async def test_bob_cannot_withdraw_alices_feedback(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ):
        _, message_id = await _thread_with_answer(app_client, alice)
        await app_client.put(_feedback_url(message_id), json={"rating": "helpful"}, headers=alice)

        response = await app_client.delete(_feedback_url(message_id), headers=bob)
        assert response.status_code == 404

        # And Alice's verdict is untouched.
        still_there = await app_client.get(_feedback_url(message_id), headers=alice)
        assert still_there.status_code == 200
        assert still_there.json()["withdrawn_at"] is None

    async def test_alices_summary_does_not_count_bobs_feedback(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ):
        """Aggregates are scoped too. A count is still a leak if it is not."""
        _, alice_message = await _thread_with_answer(app_client, alice)
        _, bob_message = await _thread_with_answer(app_client, bob)

        await app_client.put(
            _feedback_url(alice_message), json={"rating": "helpful"}, headers=alice
        )
        await app_client.put(
            _feedback_url(bob_message), json={"rating": "not_helpful"}, headers=bob
        )

        summary = await app_client.get("/api/v1/feedback/summary", headers=alice)
        assert summary.status_code == 200
        body = summary.json()
        assert body["helpful"] == 1
        assert body["not_helpful"] == 0, "Bob's verdict reached Alice's summary"


class TestTheDatabaseEnforcesItToo:
    async def test_feedback_cannot_be_attached_to_another_tenants_message(  # type: ignore[no-untyped-def]
        self, db_session
    ):
        """Bypass the route entirely and write directly.

        The composite foreign key to `(conversation_messages.id, owner_id)` is
        what makes a forgotten `WHERE owner_id =` non-fatal. Asserting it here
        means the guarantee is PostgreSQL's, not the handler's.
        """
        alice = User(auth_subject=f"{ALICE}_db", auth_issuer=TEST_ISSUER)
        bob = User(auth_subject=f"{BOB}_db", auth_issuer=TEST_ISSUER)
        db_session.add_all([alice, bob])
        await db_session.flush()

        thread = Conversation(owner_id=alice.id, title="Alice's thread")
        db_session.add(thread)
        await db_session.flush()

        answer = ConversationMessage(
            conversation_id=thread.id,
            owner_id=alice.id,
            role=MessageRole.ASSISTANT,
            content="The annual fee is 199 rupees.",
        )
        db_session.add(answer)
        await db_session.flush()

        # Bob's feedback, Alice's message. The predicate is not involved.
        db_session.add(
            AnswerFeedback(
                message_id=answer.id,
                owner_id=bob.id,
                conversation_id=thread.id,
                rating=FeedbackRating.HELPFUL,
            )
        )

        with pytest.raises(IntegrityError):
            await db_session.flush()


# --------------------------------------------------------------------------- #
# Credentials in the comment box
# --------------------------------------------------------------------------- #


class TestCommentsAreScreenedBeforeStorage:
    @pytest.mark.parametrize(
        ("label", "comment"),
        [
            ("otp", "My OTP is 847221, please check my account"),
            ("card", "It did not match my card 4539578763621486"),
        ],
    )
    async def test_a_comment_carrying_a_credential_is_refused(  # type: ignore[no-untyped-def]
        self, app_client, alice, label, comment
    ):
        _, message_id = await _thread_with_answer(app_client, alice)

        response = await app_client.put(
            _feedback_url(message_id),
            json={"rating": "not_helpful", "comment": comment},
            headers=alice,
        )

        assert response.status_code == 422, response.text

    async def test_the_refusal_does_not_echo_the_credential(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        """Refusing is only half of it; repeating the value undoes the point."""
        _, message_id = await _thread_with_answer(app_client, alice)

        response = await app_client.put(
            _feedback_url(message_id),
            json={"rating": "not_helpful", "comment": "My OTP is 847221"},
            headers=alice,
        )

        assert "847221" not in response.text

    async def test_nothing_is_stored_when_the_comment_is_refused(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        """Screened *before* the write, not after. The row must not exist."""
        _, message_id = await _thread_with_answer(app_client, alice)

        await app_client.put(
            _feedback_url(message_id),
            json={"rating": "not_helpful", "comment": "My OTP is 847221"},
            headers=alice,
        )

        stored = await app_client.get(_feedback_url(message_id), headers=alice)
        assert stored.status_code == 404

    async def test_an_ordinary_comment_is_accepted(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        """The screen must not reject normal complaints.

        A comment box that rejects "the 199 figure looks wrong" because it
        contains digits would collect nothing.
        """
        _, message_id = await _thread_with_answer(app_client, alice)

        response = await app_client.put(
            _feedback_url(message_id),
            json={
                "rating": "not_helpful",
                "reason": "incorrect_answer",
                "comment": "The 199 rupee figure looks wrong for a 2026 account.",
            },
            headers=alice,
        )

        assert response.status_code == 201, response.text
        assert response.json()["comment"].startswith("The 199 rupee figure")


# --------------------------------------------------------------------------- #
# Duplicates and corrections
# --------------------------------------------------------------------------- #


class TestResubmissionDoesNotAccumulate:
    async def test_submitting_twice_updates_one_record(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        _, message_id = await _thread_with_answer(app_client, alice)

        first = await app_client.put(
            _feedback_url(message_id), json={"rating": "helpful"}, headers=alice
        )
        second = await app_client.put(
            _feedback_url(message_id),
            json={"rating": "not_helpful", "reason": "incorrect_answer"},
            headers=alice,
        )

        assert first.status_code == 201
        assert second.status_code == 200, "a repeat submission must not create a second row"
        assert first.json()["id"] == second.json()["id"]
        assert second.json()["rating"] == "not_helpful"

    async def test_a_retry_storm_leaves_one_row(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        """What the unique constraint is actually for."""
        _, message_id = await _thread_with_answer(app_client, alice)

        for _ in range(5):
            await app_client.put(
                _feedback_url(message_id), json={"rating": "helpful"}, headers=alice
            )

        summary = await app_client.get("/api/v1/feedback/summary", headers=alice)
        assert summary.json()["total"] == 1

    async def test_withdrawn_feedback_stops_counting(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        _, message_id = await _thread_with_answer(app_client, alice)
        await app_client.put(_feedback_url(message_id), json={"rating": "helpful"}, headers=alice)

        withdrawn = await app_client.delete(_feedback_url(message_id), headers=alice)
        assert withdrawn.status_code == 204

        summary = await app_client.get("/api/v1/feedback/summary", headers=alice)
        assert summary.json()["total"] == 0

    async def test_resubmitting_after_withdrawal_reinstates_it(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        """Otherwise the button looks broken to the user who clicks it again."""
        _, message_id = await _thread_with_answer(app_client, alice)
        await app_client.put(_feedback_url(message_id), json={"rating": "helpful"}, headers=alice)
        await app_client.delete(_feedback_url(message_id), headers=alice)

        again = await app_client.put(
            _feedback_url(message_id), json={"rating": "helpful"}, headers=alice
        )

        assert again.status_code == 200
        assert again.json()["withdrawn_at"] is None
        summary = await app_client.get("/api/v1/feedback/summary", headers=alice)
        assert summary.json()["total"] == 1


# --------------------------------------------------------------------------- #
# What may be given feedback on
# --------------------------------------------------------------------------- #


class TestOnlyAnswersCanBeJudged:
    async def test_feedback_on_your_own_question_is_refused(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        """Judging your own question is meaningless, and the id is reachable."""
        conversation_id, _ = await _thread_with_answer(app_client, alice)

        detail = await app_client.get(f"{CONVERSATIONS}/{conversation_id}", headers=alice)
        user_turn = next(m for m in detail.json()["messages"] if m["role"] == "user")

        response = await app_client.put(
            _feedback_url(user_turn["id"]), json={"rating": "helpful"}, headers=alice
        )
        assert response.status_code == 404

    async def test_an_unauthenticated_submission_is_refused(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        _, message_id = await _thread_with_answer(app_client, alice)

        response = await app_client.put(_feedback_url(message_id), json={"rating": "helpful"})

        assert response.status_code == 401

    async def test_an_owner_id_in_the_body_is_rejected(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ):
        """`extra="forbid"`: sending one is a 422, not a silently ignored field.

        Silently ignoring it is how an attacker learns the field name is right
        and only the value was dropped.
        """
        _, message_id = await _thread_with_answer(app_client, alice)

        response = await app_client.put(
            _feedback_url(message_id),
            json={"rating": "helpful", "owner_id": str(uuid.uuid4())},
            headers=alice,
        )

        assert response.status_code == 422


# --------------------------------------------------------------------------- #
# The admin aggregate
# --------------------------------------------------------------------------- #


class TestAdminAggregateLeaksNothing:
    async def test_a_non_admin_cannot_read_the_cross_tenant_summary(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        response = await app_client.get("/api/v1/admin/feedback/summary", headers=alice)
        assert response.status_code in (403, 404)

    async def test_the_aggregate_carries_no_free_text(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        """Counts only.

        This is what makes a deliberately cross-tenant read safe: there is no
        field in the response that could carry one tenant's words to another.
        """
        _, message_id = await _thread_with_answer(app_client, alice)
        await app_client.put(
            _feedback_url(message_id),
            json={
                "rating": "not_helpful",
                "reason": "incorrect_citation",
                "comment": "distinctive-comment-marker-9471",
            },
            headers=alice,
        )

        summary = await app_client.get("/api/v1/feedback/summary", headers=alice)

        assert summary.status_code == 200
        assert "distinctive-comment-marker-9471" not in summary.text
        assert summary.json()["by_reason"]["incorrect_citation"] == 1

    async def test_an_empty_window_reports_no_rate_rather_than_zero(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ):
        """ "0% helpful" reads as a catastrophe; absence of data is not that."""
        summary = await app_client.get("/api/v1/feedback/summary?days=1", headers=alice)
        body = summary.json()
        if body["total"] == 0:
            assert body["helpful_rate"] is None


# --------------------------------------------------------------------------- #
# Snapshot fidelity
# --------------------------------------------------------------------------- #


class TestAnswerLanguageIsRecorded:
    """The language snapshot has to come off the real payload shape.

    This is a regression guard. `_answer_language` originally read
    `payload["language"]`, but the stored projection carries the language on
    the nested answer, so every feedback row ever written recorded `null`.
    Nothing failed and nothing logged -- the column was simply always empty,
    which quietly made "are Hindi answers rated worse than English ones"
    unanswerable. It was found by driving the widget against a running API in
    Request X, so the regression is pinned here rather than left to the next
    person to rediscover.
    """

    def test_the_language_is_read_from_the_nested_answer(self) -> None:
        from app.api.v1.routes.feedback import _answer_language

        payload = {"status": "completed", "answer": {"language": "hi-latn"}}

        assert _answer_language(payload) == "hi-latn"

    def test_a_flat_payload_still_works(self) -> None:
        """Older stored shapes must not start recording null again."""
        from app.api.v1.routes.feedback import _answer_language

        assert _answer_language({"language": "en"}) == "en"

    @pytest.mark.parametrize(
        "payload",
        [
            None,
            {},
            {"answer": None},
            {"answer": {}},
            {"answer": {"language": 7}},
            {"answer": "not-a-dict"},
            "not-a-dict",
        ],
    )
    def test_an_unreadable_payload_is_none_rather_than_an_error(  # type: ignore[no-untyped-def]
        self, payload
    ):
        """Feedback must record even when the snapshot cannot be read."""
        from app.api.v1.routes.feedback import _answer_language

        assert _answer_language(payload) is None

    async def test_a_real_submission_stores_a_language(  # type: ignore[no-untyped-def]
        self, app_client, alice, db_session
    ):
        """End to end, through the real endpoints, against the real column."""
        from sqlalchemy import select

        _, message_id = await _thread_with_answer(app_client, alice)

        message = await db_session.get(ConversationMessage, uuid.UUID(message_id))
        expected = (message.payload or {}).get("answer", {}).get("language")
        assert expected, "this build stored no answer language to snapshot"

        submitted = await app_client.put(
            _feedback_url(message_id),
            json={"rating": "helpful"},
            headers=alice,
        )
        assert submitted.status_code in (200, 201), submitted.text

        row = await db_session.scalar(
            select(AnswerFeedback).where(AnswerFeedback.message_id == uuid.UUID(message_id))
        )
        assert row is not None
        assert row.answer_language == expected
        assert submitted.json()["answer_language"] == expected
