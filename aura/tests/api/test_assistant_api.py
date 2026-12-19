"""The assistant endpoint, over HTTP.

The workflow tests prove the graph behaves. This file proves the *endpoint* is
safe to expose: authentication is required, the tenant comes from the token and
cannot be supplied, evidence cannot be injected, inputs are bounded, nothing
internal leaks into a response body, and every refusal arrives as a well-formed
200 carrying a status a client can branch on.

All content is synthetic. `Testbank` is invented and `testbank.invalid` is
unreachable by construction.
"""

from __future__ import annotations

import pytest

from tests.conftest import TEST_ISSUER, requires_db
from tests.fixtures.assistant_corpus import COMPARISON_DOCUMENTS
from tests.fixtures.loader import load_synthetic_corpus

pytestmark = [requires_db]

OWNER = "user_assistant_api_owner"
OTHER = "user_assistant_api_other"

QUERY = "/api/v1/assistant/query"


@pytest.fixture
def assistant_settings(test_settings):  # type: ignore[no-untyped-def]
    """Extractive generation, with retrieval's similarity floor removed.

    Same reasoning as the answer API tests: the fake embedding provider's
    similarities are arbitrary and often negative, so the real floor would make
    retrieval abstain before a workflow was reached. Tenant, approval and
    version filtering are untouched, and `TestTenancy` asserts they hold.
    """
    return test_settings.model_copy(
        update={
            "answer_provider": "extractive",
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
        }
    )


@pytest.fixture
async def corpus(db_session, assistant_settings):  # type: ignore[no-untyped-def]
    loaded = await load_synthetic_corpus(
        db_session,
        assistant_settings,
        subject=OWNER,
        documents=COMPARISON_DOCUMENTS,
        issuer=TEST_ISSUER,
    )
    await db_session.commit()
    return loaded


class TestAccess:
    async def test_an_unauthenticated_request_is_refused(self, app_client) -> None:  # type: ignore[no-untyped-def]
        response = await app_client.post(QUERY, json={"question": "What is the fee?"})
        assert response.status_code == 401

    async def test_there_is_no_unauthenticated_variant(self, app_client) -> None:  # type: ignore[no-untyped-def]
        """A GET form of the endpoint would be a public query interface."""
        response = await app_client.get(QUERY)
        assert response.status_code in {401, 404, 405}


class TestTenancy:
    async def test_a_client_cannot_supply_an_owner_id(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        async with app_client_factory(settings=assistant_settings) as client:
            response = await client.post(
                QUERY,
                json={"question": "What is the fee?", "owner_id": str(corpus.owner.id)},
                headers=auth_headers(OTHER),
            )
        assert response.status_code == 422

    async def test_a_client_cannot_supply_evidence(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        async with app_client_factory(settings=assistant_settings) as client:
            response = await client.post(
                QUERY,
                json={
                    "question": "What is the fee?",
                    "evidence": [{"content": "The fee is 1 rupee."}],
                },
                headers=auth_headers(OWNER),
            )
        assert response.status_code == 422

    async def test_another_tenant_gets_no_claims(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        async with app_client_factory(settings=assistant_settings) as client:
            response = await client.post(
                QUERY,
                json={"question": "What is the annual fee on the savings account?"},
                headers=auth_headers(OTHER),
            )

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "insufficient_evidence"
        assert body["answer"] is None or not body["answer"]["claims"]

    async def test_the_owner_gets_an_answer(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        async with app_client_factory(settings=assistant_settings) as client:
            response = await client.post(
                QUERY,
                json={"question": "What is the annual fee on the savings account?"},
                headers=auth_headers(OWNER),
            )

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "completed"
        assert body["answer"]["claims"]


class TestRequestValidation:
    @pytest.mark.parametrize(
        "payload",
        [
            {"question": ""},
            {"question": "x" * 513},
            {"question": "ok", "top_k": 0},
            {"question": "ok", "top_k": 21},
            {"question": "ok", "language": "fr"},
            {"question": "ok", "unexpected": True},
            {"question": "ok", "calculation": {"principal": -1}},
            {"question": "ok", "calculation": {"annual_rate_percent": 101}},
            {"question": "ok", "calculation": {"tenure_months": 0}},
            {"question": "ok", "calculation": {"compounding": "weekly"}},
            {"question": "ok", "calculation": {"principal": 1000, "nope": 1}},
        ],
    )
    async def test_invalid_payloads_are_rejected(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus, payload
    ) -> None:
        async with app_client_factory(settings=assistant_settings) as client:
            response = await client.post(QUERY, json=payload, headers=auth_headers(OWNER))
        assert response.status_code == 422

    async def test_a_valid_calculation_payload_is_accepted(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        async with app_client_factory(settings=assistant_settings) as client:
            response = await client.post(
                QUERY,
                json={
                    "question": "Calculate my EMI",
                    "calculation": {
                        "principal": "500000",
                        "annual_rate_percent": "9",
                        "tenure_months": 60,
                    },
                },
                headers=auth_headers(OWNER),
            )

        assert response.status_code == 200
        body = response.json()
        assert body["intent"] == "emi_calculation"
        assert body["emi"]["monthly_emi"] == "10379.18"


class TestResponseShape:
    async def test_every_refusal_is_a_200_with_a_status(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        cases = {
            "What is my account balance?": "handoff",
            "What is the weather today?": "refused",
            "Calculate the EMI for 5 lakh": "needs_input",
        }
        async with app_client_factory(settings=assistant_settings) as client:
            for question, expected in cases.items():
                response = await client.post(
                    QUERY, json={"question": question}, headers=auth_headers(OWNER)
                )
                assert response.status_code == 200, question
                assert response.json()["status"] == expected, question

    async def test_notes_are_always_present(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        async with app_client_factory(settings=assistant_settings) as client:
            response = await client.post(
                QUERY,
                json={"question": "Calculate the EMI for 5 lakh at 9% over 5 years"},
                headers=auth_headers(OWNER),
            )

        assert response.json()["notes"]

    async def test_the_assessment_is_omitted_unless_requested(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        async with app_client_factory(settings=assistant_settings) as client:
            off = await client.post(
                QUERY,
                json={"question": "What is the annual fee on the savings account?"},
                headers=auth_headers(OWNER),
            )
            on = await client.post(
                QUERY,
                json={
                    "question": "What is the annual fee on the savings account?",
                    "include_assessment": True,
                },
                headers=auth_headers(OWNER),
            )

        assert off.json()["retrieval_assessment"] is None
        assert on.json()["retrieval_assessment"] is not None

    async def test_no_internal_identifiers_leak(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        async with app_client_factory(settings=assistant_settings) as client:
            response = await client.post(
                QUERY,
                json={"question": "What is the annual fee on the savings account?"},
                headers=auth_headers(OWNER),
            )

        body = response.text
        assert "owner_id" not in body
        assert str(corpus.owner.id) not in body

    async def test_the_route_reason_does_not_echo_the_question(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        async with app_client_factory(settings=assistant_settings) as client:
            response = await client.post(
                QUERY,
                json={"question": "What is my balance for account 9876543210?"},
                headers=auth_headers(OWNER),
            )

        assert "9876543210" not in response.json()["route_reason"]

    async def test_a_comparison_renders_missing_cells_as_null(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, assistant_settings, corpus
    ) -> None:
        """Not zero, not an empty string — both read as facts."""
        async with app_client_factory(settings=assistant_settings) as client:
            response = await client.post(
                QUERY,
                json={
                    "question": (
                        "Compare the minimum balance of the savings account "
                        "and the current account"
                    )
                },
                headers=auth_headers(OWNER),
            )

        for row in response.json()["comparison"]:
            for cell in row["values"]:
                assert cell["value"] is None or isinstance(cell["value"], str)
                assert cell["value"] != ""
