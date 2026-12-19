"""Persistent conversations, over HTTP.

The lifecycle, pagination, bounds and idempotency. Cross-tenant access is
tested separately and harder in `tests/security/test_conversation_security.py`.

All content is synthetic. `Testbank` is invented and `testbank.invalid` is
unreachable by construction.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from tests.conftest import TEST_ISSUER, requires_db
from tests.fixtures.assistant_corpus import COMPARISON_DOCUMENTS
from tests.fixtures.loader import load_synthetic_corpus

pytestmark = [requires_db]

OWNER = "user_conversations_api_owner"

CONVERSATIONS = "/api/v1/conversations"


@pytest.fixture
def conversation_settings(test_settings):  # type: ignore[no-untyped-def]
    """Extractive generation, with retrieval's similarity floor removed.

    Same reasoning as the assistant API tests: the fake embedding provider's
    similarities are arbitrary, so the real floor would abstain before a
    workflow ran. Tenant, approval and version filtering are untouched.
    """
    return test_settings.model_copy(
        update={
            "answer_provider": "extractive",
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
        }
    )


@pytest.fixture
async def corpus(db_session, conversation_settings):  # type: ignore[no-untyped-def]
    loaded = await load_synthetic_corpus(
        db_session,
        conversation_settings,
        subject=OWNER,
        documents=COMPARISON_DOCUMENTS,
        issuer=TEST_ISSUER,
    )
    await db_session.commit()
    return loaded


async def _open(client, headers, **body):  # type: ignore[no-untyped-def]
    response = await client.post(CONVERSATIONS, json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


class TestAccess:
    async def test_every_route_refuses_an_unauthenticated_caller(self, app_client) -> None:  # type: ignore[no-untyped-def]
        """A conversation is personal history; none of this is public."""
        some_id = str(uuid.uuid4())
        calls = [
            app_client.post(CONVERSATIONS, json={}),
            app_client.get(CONVERSATIONS),
            app_client.get(f"{CONVERSATIONS}/{some_id}"),
            app_client.patch(f"{CONVERSATIONS}/{some_id}", json={"title": "x"}),
            app_client.delete(f"{CONVERSATIONS}/{some_id}"),
            app_client.post(f"{CONVERSATIONS}/{some_id}/messages", json={"question": "hi"}),
        ]
        for call in calls:
            assert (await call).status_code == 401

    async def test_a_client_cannot_supply_an_owner_id(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings
    ) -> None:
        async with app_client_factory(settings=conversation_settings) as client:
            response = await client.post(
                CONVERSATIONS,
                json={"title": "Mine", "owner_id": str(uuid.uuid4())},
                headers=auth_headers(OWNER),
            )
        assert response.status_code == 422


class TestLifecycle:
    async def test_create_list_rename_archive_and_restore(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            assert created["title"] == "New conversation"
            assert created["archived_at"] is None
            assert created["message_count"] == 0

            listed = await client.get(CONVERSATIONS, headers=headers)
            assert listed.status_code == 200
            assert any(item["id"] == created["id"] for item in listed.json()["items"])

            renamed = await client.patch(
                f"{CONVERSATIONS}/{created['id']}",
                json={"title": "Debit card fees"},
                headers=headers,
            )
            assert renamed.status_code == 200
            assert renamed.json()["title"] == "Debit card fees"

            archived = await client.patch(
                f"{CONVERSATIONS}/{created['id']}",
                json={"archived": True},
                headers=headers,
            )
            assert archived.status_code == 200
            assert archived.json()["archived_at"] is not None

            # Archived threads leave the default listing but are not destroyed.
            default_list = await client.get(CONVERSATIONS, headers=headers)
            assert all(item["id"] != created["id"] for item in default_list.json()["items"])

            with_archived = await client.get(
                CONVERSATIONS, params={"include_archived": True}, headers=headers
            )
            assert any(item["id"] == created["id"] for item in with_archived.json()["items"])

            restored = await client.patch(
                f"{CONVERSATIONS}/{created['id']}",
                json={"archived": False},
                headers=headers,
            )
            assert restored.json()["archived_at"] is None

    async def test_delete_is_permanent(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            deleted = await client.delete(f"{CONVERSATIONS}/{created['id']}", headers=headers)
            assert deleted.status_code == 204

            gone = await client.get(f"{CONVERSATIONS}/{created['id']}", headers=headers)
            assert gone.status_code == 404

    async def test_an_empty_patch_is_rejected(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings
    ) -> None:
        """Silently succeeding on a no-op would let a broken client believe a
        rename happened."""
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            response = await client.patch(
                f"{CONVERSATIONS}/{created['id']}", json={}, headers=headers
            )
        assert response.status_code == 409

    async def test_an_unknown_id_is_not_found(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings
    ) -> None:
        async with app_client_factory(settings=conversation_settings) as client:
            response = await client.get(
                f"{CONVERSATIONS}/{uuid.uuid4()}", headers=auth_headers(OWNER)
            )
        assert response.status_code == 404

    async def test_a_malformed_id_is_a_validation_error(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings
    ) -> None:
        async with app_client_factory(settings=conversation_settings) as client:
            response = await client.get(f"{CONVERSATIONS}/not-a-uuid", headers=auth_headers(OWNER))
        assert response.status_code == 422


class TestMessages:
    async def test_a_question_stores_both_turns(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            response = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What is the annual fee on the savings account?"},
                headers=headers,
            )
            assert response.status_code == 201, response.text
            body = response.json()

            assert body["user_message"]["role"] == "user"
            assert body["assistant_message"]["role"] == "assistant"
            assert body["assistant_message"]["intent"]
            assert body["assistant_message"]["status"]
            assert body["idempotent_replay"] is False
            assert body["conversation"]["message_count"] == 2

    async def test_retrieval_diagnostics_are_stored_when_asked_for(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        """`include_assessment` has to exist here *because* the response is
        stored: a thread reopened tomorrow must explain why its evidence was
        or was not sufficient, exactly as it did when it was first answered."""
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            live = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={
                    "question": "What is the annual fee on the savings account?",
                    "include_assessment": True,
                },
                headers=headers,
            )
            assert live.status_code == 201, live.text
            shown = live.json()["assistant_message"]["response"]["retrieval_assessment"]
            assert shown is not None, "the assessment was not returned live"

            reloaded = await client.get(f"{CONVERSATIONS}/{created['id']}", headers=headers)

        stored = reloaded.json()["messages"][1]["response"]["retrieval_assessment"]
        assert stored == shown

    async def test_diagnostics_are_absent_unless_requested(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        """Default off, matching `/assistant/query`."""
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            response = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What is the annual fee on the savings account?"},
                headers=headers,
            )

        assert response.json()["assistant_message"]["response"]["retrieval_assessment"] is None

    async def test_the_first_question_names_an_unnamed_thread(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            response = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What is the annual fee?"},
                headers=headers,
            )
        assert response.json()["conversation"]["title"] == "What is the annual fee?"

    async def test_a_user_supplied_title_is_not_overwritten(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers, title="Fees research")
            response = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What is the annual fee?"},
                headers=headers,
            )
        assert response.json()["conversation"]["title"] == "Fees research"

    async def test_a_reloaded_thread_returns_the_stored_turns(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What is the annual fee?"},
                headers=headers,
            )
            detail = await client.get(f"{CONVERSATIONS}/{created['id']}", headers=headers)

        assert detail.status_code == 200
        body = detail.json()
        assert body["total_messages"] == 2
        roles = [message["role"] for message in body["messages"]]
        assert roles == ["user", "assistant"], "a transcript must read oldest first"
        assert body["messages"][0]["response"] is None
        assert body["messages"][1]["response"] is not None

    async def test_turns_stay_in_order_across_several_questions(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        """An answer must never sort above the question it answers.

        Both rows of a turn are written in one transaction, and PostgreSQL's
        `now()` is the *transaction* timestamp — so they would share a
        `created_at` and the order would be decided by a random UUID. The
        column defaults to `clock_timestamp()` and the query breaks ties on
        `role` for exactly this reason.
        """
        headers = auth_headers(OWNER)
        questions = [
            "What is the annual fee?",
            "What is the minimum balance?",
            "What documents are required?",
        ]
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            for question in questions:
                await client.post(
                    f"{CONVERSATIONS}/{created['id']}/messages",
                    json={"question": question},
                    headers=headers,
                )
            detail = await client.get(f"{CONVERSATIONS}/{created['id']}", headers=headers)

        messages = detail.json()["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant"] * 3
        assert [m["content"] for m in messages if m["role"] == "user"] == questions

    async def test_citations_survive_a_reload(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        """The stored payload must carry the evidence, not just the prose.

        An answer that loses its citations on reload is worse than no history:
        it looks equally authoritative and can no longer be checked.
        """
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            live = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What is the annual fee on the savings account?"},
                headers=headers,
            )
            reloaded = await client.get(f"{CONVERSATIONS}/{created['id']}", headers=headers)

        live_answer = live.json()["assistant_message"]["response"]["answer"]
        stored_answer = reloaded.json()["messages"][1]["response"]["answer"]
        assert live_answer == stored_answer

        if live_answer is not None and live_answer["claims"]:
            assert stored_answer["claims"][0]["citations"], "citations were dropped"

    async def test_a_calculation_survives_persistence_exactly(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        """The headline requirement: money must not pass through a float.

        10746.95 is the published instalment for this loan. A round trip
        through JSONB that produced 10746.949999999999 would be a defect a
        user could act on.
        """
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "Calculate EMI for a loan of 500000 at 10.5% for 60 months."},
                headers=headers,
            )
            reloaded = await client.get(f"{CONVERSATIONS}/{created['id']}", headers=headers)

        emi = reloaded.json()["messages"][1]["response"]["emi"]
        assert emi is not None
        assert emi["monthly_emi"] == "10746.95"
        assert Decimal(emi["monthly_emi"]) == Decimal("10746.95")
        # A JSON number would have decoded as float; a string is the contract.
        assert isinstance(emi["monthly_emi"], str)

    async def test_an_archived_thread_refuses_new_messages(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            await client.patch(
                f"{CONVERSATIONS}/{created['id']}",
                json={"archived": True},
                headers=headers,
            )
            response = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What is the annual fee?"},
                headers=headers,
            )
        assert response.status_code == 409


class TestIdempotency:
    async def test_a_resubmitted_key_returns_the_same_turn(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        """A client that retries after a timeout must not ask twice.

        Two turns for one question is not only noise: the second answer could
        differ, leaving a transcript that contradicts itself.
        """
        headers = auth_headers(OWNER)
        key = "submission-0001"
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            body = {"question": "What is the annual fee?", "client_message_id": key}

            first = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages", json=body, headers=headers
            )
            second = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages", json=body, headers=headers
            )
            detail = await client.get(f"{CONVERSATIONS}/{created['id']}", headers=headers)

        assert first.status_code == 201
        assert first.json()["idempotent_replay"] is False
        assert second.status_code == 200
        assert second.json()["idempotent_replay"] is True

        assert second.json()["user_message"]["id"] == first.json()["user_message"]["id"]
        assert second.json()["assistant_message"]["id"] == first.json()["assistant_message"]["id"]
        assert detail.json()["total_messages"] == 2, "a retry stored a duplicate turn"

    async def test_distinct_keys_store_distinct_turns(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            for key in ("a", "b"):
                await client.post(
                    f"{CONVERSATIONS}/{created['id']}/messages",
                    json={"question": "What is the annual fee?", "client_message_id": key},
                    headers=headers,
                )
            detail = await client.get(f"{CONVERSATIONS}/{created['id']}", headers=headers)
        assert detail.json()["total_messages"] == 4


class TestBounds:
    async def test_an_oversized_question_is_rejected(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            response = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "x" * 513},
                headers=headers,
            )
        assert response.status_code == 422

    async def test_an_empty_question_is_rejected(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            response = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": ""},
                headers=headers,
            )
        assert response.status_code == 422

    async def test_an_oversized_title_is_rejected(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings
    ) -> None:
        async with app_client_factory(settings=conversation_settings) as client:
            response = await client.post(
                CONVERSATIONS, json={"title": "t" * 201}, headers=auth_headers(OWNER)
            )
        assert response.status_code == 422

    async def test_an_oversized_idempotency_key_is_rejected(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, corpus
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            response = await client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What is the fee?", "client_message_id": "k" * 65},
                headers=headers,
            )
        assert response.status_code == 422

    @pytest.mark.parametrize("limit", [0, 101])
    async def test_list_limits_are_bounded(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings, limit
    ) -> None:
        """An unbounded page size is a denial-of-service lever."""
        async with app_client_factory(settings=conversation_settings) as client:
            response = await client.get(
                CONVERSATIONS, params={"limit": limit}, headers=auth_headers(OWNER)
            )
        assert response.status_code == 422

    async def test_pagination_returns_distinct_pages(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            for index in range(3):
                await _open(client, headers, title=f"Thread {index}")

            first = await client.get(
                CONVERSATIONS, params={"limit": 2, "offset": 0}, headers=headers
            )
            second = await client.get(
                CONVERSATIONS, params={"limit": 2, "offset": 2}, headers=headers
            )

        assert first.json()["total"] >= 3
        assert len(first.json()["items"]) == 2
        first_ids = {item["id"] for item in first.json()["items"]}
        second_ids = {item["id"] for item in second.json()["items"]}
        assert first_ids & second_ids == set(), "pages overlapped"

    async def test_message_pagination_is_bounded(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, conversation_settings
    ) -> None:
        headers = auth_headers(OWNER)
        async with app_client_factory(settings=conversation_settings) as client:
            created = await _open(client, headers)
            response = await client.get(
                f"{CONVERSATIONS}/{created['id']}",
                params={"limit": 201},
                headers=headers,
            )
        assert response.status_code == 422
