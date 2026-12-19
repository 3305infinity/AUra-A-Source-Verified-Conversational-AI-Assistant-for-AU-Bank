"""Follow-up questions over persisted conversation history.

Request R made conversations durable; the assistant still read none of them.
These tests run the real HTTP route against a real database, so what is under
test is the whole path: the owner-scoped history read, reference resolution,
and the fact that a resolved follow-up goes through ordinary retrieval rather
than a separate, looser one.

The properties worth stating up front, because they are what the tests are
shaped around:

* A follow-up retrieves **fresh** evidence. Nothing is carried between turns
  except a resolved question string.
* A previous **assistant** answer is never a referent and never evidence, so
  an answer that was wrong in turn two cannot contaminate turn three.
* History cannot cross a conversation or a tenant.

All content is synthetic. No AU Bank content is indexed in this environment,
so nothing here says anything about real AU Bank answer quality.
"""

from __future__ import annotations

import pytest

from tests.conftest import requires_db

pytestmark = [requires_db]

CONVERSATIONS = "/api/v1/conversations"

ALICE = "user_multiturn_alice"
BOB = "user_multiturn_bob"


@pytest.fixture
def alice(auth_headers):  # type: ignore[no-untyped-def]
    return auth_headers(ALICE)


@pytest.fixture
def bob(auth_headers):  # type: ignore[no-untyped-def]
    return auth_headers(BOB)


async def open_thread(client, headers, title="Thread"):  # type: ignore[no-untyped-def]
    response = await client.post(CONVERSATIONS, json={"title": title}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def send(client, headers, thread_id, question, **extra):  # type: ignore[no-untyped-def]
    response = await client.post(
        f"{CONVERSATIONS}/{thread_id}/messages",
        json={"question": question, **extra},
        headers=headers,
    )
    assert response.status_code in {200, 201}, response.text
    return response.json()


def assistant_payload(turn):  # type: ignore[no-untyped-def]
    """The stored structured result for the assistant turn.

    The read model calls this `response`; the column behind it is `payload`.
    Asserting on the read model is the right level here — it is what a client
    actually receives.
    """
    payload = turn["assistant_message"]["response"]
    assert payload is not None, "the assistant turn should carry a structured response"
    return payload


# --------------------------------------------------------------------------- #
# Reference resolution
# --------------------------------------------------------------------------- #


class TestFollowUpResolution:
    async def test_a_follow_up_resolves_the_product_from_the_previous_turn(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        thread = await open_thread(app_client, alice)
        await send(app_client, alice, thread, "Tell me about the credit card.")

        turn = await send(app_client, alice, thread, "What about its fees?")
        payload = assistant_payload(turn)

        assert payload["referents"] == ["credit card"]
        assert "credit card" in payload["resolved_question"]

    async def test_the_users_own_words_are_stored_unchanged(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        """Resolution must not rewrite the transcript. A user re-reading the
        thread should see what they typed, not what the system inferred."""
        thread = await open_thread(app_client, alice)
        await send(app_client, alice, thread, "Tell me about the home loan.")

        turn = await send(app_client, alice, thread, "What about its fees?")

        assert turn["user_message"]["content"] == "What about its fees?"

    async def test_a_resolution_is_reported_so_a_user_can_correct_it(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        """An answer about the wrong product is only recoverable if the user
        can see which product was understood."""
        thread = await open_thread(app_client, alice)
        await send(app_client, alice, thread, "Tell me about the fixed deposit.")

        turn = await send(app_client, alice, thread, "What documents are required for it?")
        payload = assistant_payload(turn)

        assert payload["resolved_question"] is not None
        assert "fixed deposit" in payload["resolved_question"]

    async def test_a_question_that_names_its_own_product_is_not_reinterpreted(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        thread = await open_thread(app_client, alice)
        await send(app_client, alice, thread, "Tell me about the home loan.")

        turn = await send(app_client, alice, thread, "What is the credit card annual fee?")
        payload = assistant_payload(turn)

        assert payload["resolved_question"] is None
        assert payload["referents"] == []

    async def test_the_first_question_in_a_thread_has_nothing_to_resolve(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        thread = await open_thread(app_client, alice)

        turn = await send(app_client, alice, thread, "What about its fees?")
        payload = assistant_payload(turn)

        assert payload["resolved_question"] is None
        assert payload["unresolved_reference"] is True

    async def test_an_unresolvable_reference_is_declared_not_guessed(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        """Better to say "I could not tell what 'it' meant" than to answer
        confidently about a product nobody named."""
        thread = await open_thread(app_client, alice)
        await send(app_client, alice, thread, "Hello there.")

        turn = await send(app_client, alice, thread, "What about its charges?")
        payload = assistant_payload(turn)

        assert payload["unresolved_reference"] is True
        assert payload["referents"] == []


class TestPreviousAnswersAreNotEvidence:
    async def test_a_product_mentioned_only_by_the_assistant_is_not_inherited(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        """The property that stops one wrong answer becoming several.

        With no indexed corpus the assistant abstains, and its abstention text
        mentions no product. The follow-up must still resolve to the locker —
        from what the *user* asked — rather than to anything the assistant
        happened to say.
        """
        thread = await open_thread(app_client, alice)
        await send(app_client, alice, thread, "Tell me about the locker.")
        await send(app_client, alice, thread, "And the personal loan?")

        # "it" is the most recent user topic: the personal loan.
        turn = await send(app_client, alice, thread, "What are its charges?")
        payload = assistant_payload(turn)

        assert payload["referents"] == ["personal loan"]

    async def test_every_turn_retrieves_its_own_evidence(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        """No evidence is carried between turns: a follow-up runs the full
        retrieval pipeline on the resolved question."""
        thread = await open_thread(app_client, alice)
        await send(app_client, alice, thread, "Tell me about the savings account.")

        turn = await send(
            app_client, alice, thread, "What about its fees?", include_assessment=True
        )
        payload = assistant_payload(turn)

        # An assessment is only produced by a retrieval that actually ran.
        assert payload["retrieval_assessment"] is not None


# --------------------------------------------------------------------------- #
# Isolation
# --------------------------------------------------------------------------- #


class TestContextCannotCrossBoundaries:
    async def test_history_does_not_leak_between_two_threads_of_one_user(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        first = await open_thread(app_client, alice, title="First")
        await send(app_client, alice, first, "Tell me about the credit card.")

        second = await open_thread(app_client, alice, title="Second")
        turn = await send(app_client, alice, second, "What about its fees?")
        payload = assistant_payload(turn)

        assert payload["referents"] == []
        assert payload["unresolved_reference"] is True

    async def test_history_does_not_leak_between_tenants(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ) -> None:
        """The history read is owner-scoped in SQL. Bob's follow-up in his own
        thread cannot see Alice's turns even though both exist."""
        alice_thread = await open_thread(app_client, alice, title="Alice")
        await send(app_client, alice, alice_thread, "Tell me about the gold loan.")

        bob_thread = await open_thread(app_client, bob, title="Bob")
        turn = await send(app_client, bob, bob_thread, "What about its fees?")
        payload = assistant_payload(turn)

        assert payload["referents"] == []
        assert payload["unresolved_reference"] is True


# --------------------------------------------------------------------------- #
# Credentials
# --------------------------------------------------------------------------- #


class TestCredentialsAreNotRetained:
    async def test_an_otp_is_redacted_before_the_row_is_written(  # type: ignore[no-untyped-def]
        self, app_client, alice, db_session
    ) -> None:
        """ "Never retain" has to mean the secret never reaches the table. A
        redaction applied at render time still leaves it in every backup."""
        from sqlalchemy import select

        from app.db.models import ConversationMessage

        thread = await open_thread(app_client, alice)
        turn = await send(app_client, alice, thread, "my otp is 448190, what is the fee?")

        assert "448190" not in turn["user_message"]["content"]

        rows = (await db_session.execute(select(ConversationMessage.content))).scalars().all()
        assert all("448190" not in content for content in rows)

    async def test_the_turn_is_refused_rather_than_answered_around(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        thread = await open_thread(app_client, alice)
        turn = await send(app_client, alice, thread, "my cvv is 834, what is the annual fee?")

        payload = assistant_payload(turn)
        assert payload["status"] == "handoff"
        assert "834" not in payload["message"]

    async def test_a_card_number_is_redacted_without_any_keyword(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        thread = await open_thread(app_client, alice)
        turn = await send(app_client, alice, thread, "is 4111111111111111 eligible for a waiver?")

        assert "4111111111111111" not in turn["user_message"]["content"]

    async def test_an_ordinary_question_with_large_numbers_is_untouched(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        """The false-positive direction. Refusing these would make the
        assistant useless for the questions it exists to answer."""
        question = "what is the processing fee on a personal loan of 500000 rupees"
        thread = await open_thread(app_client, alice)
        turn = await send(app_client, alice, thread, question)

        assert turn["user_message"]["content"] == question
        assert assistant_payload(turn)["status"] != "handoff"


class TestStoredPayloadCompatibility:
    async def test_a_turn_stored_before_this_change_still_renders(  # type: ignore[no-untyped-def]
        self, app_client, alice, db_session
    ) -> None:
        """Threads written by the Request R build have no resolution fields.

        `AssistantResponse` forbids extra keys, so the new fields had to be
        optional with defaults rather than required — otherwise every existing
        conversation would come back with `response: null` and degrade to
        plain text the first time a user reopened it.
        """
        from sqlalchemy import select

        from app.db.models import ConversationMessage, MessageRole

        thread = await open_thread(app_client, alice)
        await send(app_client, alice, thread, "What is the annual fee?")

        # Strip the three Request T keys from the stored payload, reproducing
        # exactly what an older build would have written.
        row = (
            (
                await db_session.execute(
                    select(ConversationMessage).where(
                        ConversationMessage.role == MessageRole.ASSISTANT
                    )
                )
            )
            .scalars()
            .first()
        )
        assert row is not None
        legacy = {
            key: value
            for key, value in row.payload.items()
            if key not in {"resolved_question", "referents", "unresolved_reference"}
        }
        row.payload = legacy
        await db_session.commit()

        response = await app_client.get(f"{CONVERSATIONS}/{thread}", headers=alice)
        assert response.status_code == 200, response.text

        messages = response.json()["messages"]
        assistant_turn = next(m for m in messages if m["role"] == "assistant")
        assert assistant_turn["response"] is not None, "an old turn must not degrade to null"
        assert assistant_turn["response"]["referents"] == []
        assert assistant_turn["response"]["resolved_question"] is None
