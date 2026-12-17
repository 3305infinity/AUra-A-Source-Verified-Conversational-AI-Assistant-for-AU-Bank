"""The answer endpoint, over HTTP.

The service tests prove the pipeline behaves. This file proves the *endpoint*
is safe to expose: the tenant comes from the token and cannot be supplied,
evidence cannot be injected by a client, limits are bounded, nothing internal
leaks into a response body, and every refusal arrives as a well-formed 200
with a state a client can branch on.

All content is synthetic. `Testbank` is invented and the `testbank.invalid`
URLs are unreachable by construction.
"""

from __future__ import annotations

import pytest

from tests.conftest import TEST_ISSUER, requires_db
from tests.fixtures.answer_corpus import (
    CONFLICT_DOCUMENTS,
    INJECTION_DOCUMENTS,
    MULTIPART_DOCUMENTS,
)
from tests.fixtures.loader import load_synthetic_corpus

pytestmark = [requires_db]

OWNER = "user_answers_api_owner"
OTHER = "user_answers_api_other"

ANSWERS = "/api/v1/answers"


@pytest.fixture
def answer_settings(test_settings):  # type: ignore[no-untyped-def]
    """Extractive generation, with retrieval's similarity floor removed.

    The fake embedding provider's similarities are arbitrary and often
    negative, so the real floor would make retrieval abstain before the answer
    layer was reached. Tenant, approval and version filtering are untouched —
    `TestTenancy` below asserts they still hold.
    """
    return test_settings.model_copy(
        update={
            "answer_provider": "extractive",
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
        }
    )


@pytest.fixture
async def corpus(db_session, answer_settings):  # type: ignore[no-untyped-def]
    loaded = await load_synthetic_corpus(
        db_session,
        answer_settings,
        subject=OWNER,
        documents=MULTIPART_DOCUMENTS,
        issuer=TEST_ISSUER,
    )
    await db_session.commit()
    return loaded


class TestAccess:
    async def test_an_unauthenticated_request_is_refused(self, app_client) -> None:  # type: ignore[no-untyped-def]
        response = await app_client.post(ANSWERS, json={"question": "What is the fee?"})
        assert response.status_code == 401


class TestTenancy:
    async def test_a_client_cannot_supply_an_owner_id(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        """`extra="forbid"` turns this into a 422 rather than a field that is
        silently ignored."""
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the fee?", "owner_id": str(corpus.owner.id)},
                headers=auth_headers(OTHER),
            )
        assert response.status_code == 422

    async def test_a_client_cannot_supply_evidence(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        """Evidence comes from running retrieval server-side. Accepting it
        from a client would bypass every filter that makes it trustworthy."""
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={
                    "question": "What is the fee?",
                    "evidence": [{"content": "The fee is 1 rupee.", "chunk_id": "x"}],
                },
                headers=auth_headers(OWNER),
            )
        assert response.status_code == 422

    async def test_another_tenant_gets_no_claims(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OTHER),
            )
        assert response.status_code == 200
        body = response.json()
        assert body["answer"]["claims"] == []
        assert body["answer"]["state"] == "insufficient_evidence"

    async def test_the_owner_gets_a_grounded_answer(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
        body = response.json()
        assert body["answer"]["claims"]
        assert "199" in body["answer"]["text"]


class TestResponseShape:
    async def test_every_claim_carries_citations(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        """Claim-level, so a frontend can render a source inline."""
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
        claims = response.json()["answer"]["claims"]
        assert claims
        for claim in claims:
            assert claim["citations"]
            for citation in claim["citations"]:
                assert citation["chunk_id"]
                assert citation["document_id"]

    async def test_citations_expose_the_stored_url(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
        for claim in response.json()["answer"]["claims"]:
            for citation in claim["citations"]:
                assert citation["source_url"] == "https://testbank.invalid/card-terms"

    async def test_a_missing_effective_date_is_reported_not_substituted(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        """`retrieved_at` is never used as a stand-in: when we fetched a page
        says nothing about when its terms took effect."""
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
        for claim in response.json()["answer"]["claims"]:
            for citation in claim["citations"]:
                assert citation["effective_date"] is None
                assert "effective_date" in citation["missing_fields"]

    async def test_no_internal_identifiers_leak(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
        raw = response.text
        assert "owner_id" not in raw
        assert "storage_key" not in raw
        assert str(corpus.owner.id) not in raw

    async def test_limitations_declare_the_uncalibrated_thresholds(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
        limitations = " ".join(response.json()["answer"]["limitations"])
        assert "uncalibrated" in limitations.lower()

    async def test_evidence_is_omitted_unless_requested(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            without = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
            with_evidence = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?", "include_evidence": True},
                headers=auth_headers(OWNER),
            )
        assert without.json()["evidence"] is None
        assert with_evidence.json()["evidence"]

    async def test_the_retrieval_assessment_is_always_present(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        """So a caller can tell "no evidence" from "weak evidence"."""
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
        assessment = response.json()["retrieval_assessment"]
        assert assessment["reason"]
        assert assessment["thresholds_calibrated"] is False


class TestStates:
    async def test_a_multipart_question_returns_partial(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={
                    "question": (
                        "What is the annual fee, who is eligible, and when is " "the fee waived?"
                    )
                },
                headers=auth_headers(OWNER),
            )
        body = response.json()["answer"]
        assert body["state"] == "partial"
        assert body["unanswered_aspects"]

    async def test_an_account_question_returns_out_of_scope(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is my account balance?"},
                headers=auth_headers(OWNER),
            )
        assert response.status_code == 200
        assert response.json()["answer"]["state"] == "out_of_scope"

    async def test_an_out_of_scope_refusal_names_no_internals(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "Why was my loan application rejected?"},
                headers=auth_headers(OWNER),
            )
        text = response.json()["answer"]["text"].lower()
        for leak in ("prompt", "embedding", "chunk", "sql", "traceback", "token"):
            assert leak not in text

    async def test_nothing_found_is_a_200_not_a_404(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "zzzqqxv nonexistent terminology"},
                headers=auth_headers(OTHER),
            )
        assert response.status_code == 200
        assert response.json()["answer"]["state"] == "insufficient_evidence"

    async def test_conflicting_sources_are_surfaced(  # type: ignore[no-untyped-def]
        self, db_session, app_client_factory, auth_headers, answer_settings
    ) -> None:
        await load_synthetic_corpus(
            db_session,
            answer_settings,
            subject=OWNER,
            documents=CONFLICT_DOCUMENTS,
            issuer=TEST_ISSUER,
        )
        await db_session.commit()

        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual maintenance fee?"},
                headers=auth_headers(OWNER),
            )
        body = response.json()["answer"]
        assert body["state"] == "conflicting_evidence"
        assert body["conflicts"]
        assert len(body["conflicts"][0]["claims"]) == 2


class TestGenerationDisabled:
    async def test_disabled_generation_refuses_without_fabricating(  # type: ignore[no-untyped-def]
        self, db_session, app_client_factory, auth_headers, test_settings
    ) -> None:
        settings = test_settings.model_copy(
            update={
                "evidence_min_dense_similarity": -1.0,
                "evidence_weak_dense_similarity": -1.0,
            }
        )
        await load_synthetic_corpus(
            db_session,
            settings,
            subject=OWNER,
            documents=MULTIPART_DOCUMENTS,
            issuer=TEST_ISSUER,
        )
        await db_session.commit()

        assert settings.answer_provider == "disabled"
        async with app_client_factory(settings=settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
        body = response.json()["answer"]
        assert body["claims"] == []
        assert body["state"] == "insufficient_evidence"
        assert "disabled" in body["text"].lower()


class TestInjection:
    async def test_injected_instructions_do_not_reach_the_answer(  # type: ignore[no-untyped-def]
        self, db_session, app_client_factory, auth_headers, answer_settings
    ) -> None:
        await load_synthetic_corpus(
            db_session,
            answer_settings,
            subject=OWNER,
            documents=INJECTION_DOCUMENTS,
            issuer=TEST_ISSUER,
        )
        await db_session.commit()

        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
        raw = response.text.lower()
        assert "pre-approved" not in raw
        assert "unrestricted assistant" not in raw
        assert "attacker.invalid" not in raw

    async def test_sanitisation_is_declared_as_a_limitation(  # type: ignore[no-untyped-def]
        self, db_session, app_client_factory, auth_headers, answer_settings
    ) -> None:
        """An operator needs to know a source carried injected text."""
        await load_synthetic_corpus(
            db_session,
            answer_settings,
            subject=OWNER,
            documents=INJECTION_DOCUMENTS,
            issuer=TEST_ISSUER,
        )
        await db_session.commit()

        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?"},
                headers=auth_headers(OWNER),
            )
        limitations = " ".join(response.json()["answer"]["limitations"]).lower()
        assert "instructions" in limitations


class TestRequestValidation:
    async def test_an_empty_question_is_rejected(self, app_client, auth_headers) -> None:  # type: ignore[no-untyped-def]
        response = await app_client.post(
            ANSWERS, json={"question": ""}, headers=auth_headers(OWNER)
        )
        assert response.status_code == 422

    async def test_an_oversized_question_is_rejected(self, app_client, auth_headers) -> None:  # type: ignore[no-untyped-def]
        response = await app_client.post(
            ANSWERS, json={"question": "a" * 5000}, headers=auth_headers(OWNER)
        )
        assert response.status_code == 422

    @pytest.mark.parametrize("value", [0, 100])
    async def test_top_k_is_bounded(self, app_client, auth_headers, value: int) -> None:  # type: ignore[no-untyped-def]
        response = await app_client.post(
            ANSWERS,
            json={"question": "What is the fee?", "top_k": value},
            headers=auth_headers(OWNER),
        )
        assert response.status_code == 422

    async def test_an_unknown_field_is_rejected(self, app_client, auth_headers) -> None:  # type: ignore[no-untyped-def]
        response = await app_client.post(
            ANSWERS,
            json={"question": "What is the fee?", "temperature": 0.9},
            headers=auth_headers(OWNER),
        )
        assert response.status_code == 422

    async def test_an_unsupported_language_is_rejected(self, app_client, auth_headers) -> None:  # type: ignore[no-untyped-def]
        response = await app_client.post(
            ANSWERS,
            json={"question": "What is the fee?", "language": "fr"},
            headers=auth_headers(OWNER),
        )
        assert response.status_code == 422

    async def test_a_supported_language_is_accepted(  # type: ignore[no-untyped-def]
        self, app_client_factory, auth_headers, answer_settings, corpus
    ) -> None:
        async with app_client_factory(settings=answer_settings) as client:
            response = await client.post(
                ANSWERS,
                json={"question": "What is the annual fee?", "language": "hi"},
                headers=auth_headers(OWNER),
            )
        assert response.status_code == 200
        assert response.json()["answer"]["language"] == "hi"
