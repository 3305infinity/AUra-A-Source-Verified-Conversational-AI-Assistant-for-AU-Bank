"""The public widget boundary, driven end to end.

These tests go through the real ASGI app: real routes, real middleware, real
database, real `AssistantService`. Nothing about the answer path is stubbed,
because the claim being tested is that a widget on a stranger's website gets
the *same* grounded, abstaining, citation-carrying answer a signed-in user
gets -- and a stub would make that claim untestable.
"""

from __future__ import annotations

import pytest

from tests.conftest import TEST_ISSUER, requires_db

pytestmark = [requires_db]

OWNER = "user_widget_owner"
OTHER = "user_widget_other"
ORIGIN = "https://customer.example.com"
WIDGET_SECRET = "widget-test-secret-at-least-32-characters-long"


@pytest.fixture
def widget_settings(test_settings):  # type: ignore[no-untyped-def]
    """Settings with the widget boundary switched on.

    The rate limits are left at their real defaults rather than raised. A test
    suite that quietly disables the limiter would pass while the limiter was
    broken, and `TestRateLimiting` below depends on the real numbers.
    """
    return test_settings.model_copy(
        update={
            "widget_session_secret": WIDGET_SECRET,
            "widget_require_origin": True,
            "answer_provider": "extractive",
            # The fake embedding provider is a deterministic hash whose cosine
            # similarities are arbitrary and frequently negative, so the real
            # floor makes retrieval abstain before the widget is reached and
            # every test here would pass vacuously. Same override, and same
            # reasoning, as `tests/integration/test_answer_service.py`.
            # Tenant, approval and version filtering are untouched.
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
        }
    )


@pytest.fixture
def widget_client(app_client_factory, widget_settings):  # type: ignore[no-untyped-def]
    return app_client_factory(settings=widget_settings)


async def register_widget(client, headers, **overrides):  # type: ignore[no-untyped-def]
    """Create a widget through the real registration endpoint."""
    body = {
        "name": "Customer site",
        "allowed_origins": [ORIGIN],
        "appearance": {"theme": "light", "accent_colour": "#7c3aed"},
    } | overrides
    response = await client.post("/api/v1/widgets", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


async def open_session(client, public_id, origin=ORIGIN):  # type: ignore[no-untyped-def]
    response = await client.post(
        f"/api/v1/widget/{public_id}/session",
        headers={"Origin": origin} if origin else {},
    )
    return response


# --------------------------------------------------------------------------- #
# Registration
# --------------------------------------------------------------------------- #


class TestRegistration:
    async def test_a_registered_widget_gets_a_random_public_id(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            headers = auth_headers(OWNER)
            first = await register_widget(client, headers)
            second = await register_widget(client, headers)

        assert first["public_id"] != second["public_id"]
        # Long enough that guessing is not a strategy, and the database
        # CHECK constraint enforces the floor independently.
        assert len(first["public_id"]) >= 16

    async def test_the_public_id_cannot_be_chosen_by_the_caller(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """A guessable embed id is one a competitor can run up a bill with.

        The attempt is refused outright rather than quietly ignored, because
        `AuraModel` sets `extra="forbid"`. That is the stronger behaviour: a
        caller who thought they were setting the id finds out they were not,
        instead of shipping a page that works by accident.
        """
        async with widget_client as client:
            response = await client.post(
                "/api/v1/widgets",
                json={
                    "name": "Customer site",
                    "allowed_origins": [ORIGIN],
                    "public_id": "acme-bank-widget",
                },
                headers=auth_headers(OWNER),
            )

        assert response.status_code == 422
        fields = {f["field"] for f in response.json()["error"]["details"]["fields"]}
        assert "public_id" in fields

    async def test_a_widget_with_no_origins_is_refused(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Not a safe default -- a silent one. It could never open a session."""
        async with widget_client as client:
            response = await client.post(
                "/api/v1/widgets",
                json={"name": "x", "allowed_origins": []},
                headers=auth_headers(OWNER),
            )

        assert response.status_code == 422

    async def test_one_tenant_cannot_read_anothers_widget(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            response = await client.get(
                f"/api/v1/widgets/{widget['id']}", headers=auth_headers(OTHER)
            )

        assert response.status_code == 404

    async def test_the_operator_view_never_carries_the_owner_id(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))

        assert "owner_id" not in widget
        assert "owner" not in widget


# --------------------------------------------------------------------------- #
# Public configuration and sessions
# --------------------------------------------------------------------------- #


class TestPublicConfig:
    async def test_the_public_config_leaks_nothing_about_the_tenant(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Request X 5.9. A widget id must not become a map of its owner.

        The operator's own label for the widget is internal too: "AU Bank
        internal staging embed" is a sentence a customer should not be able to
        read off a public endpoint.
        """
        async with widget_client as client:
            widget = await register_widget(
                client, auth_headers(OWNER), name="Internal staging embed"
            )
            response = await client.get(
                f"/api/v1/widget/{widget['public_id']}/config",
                headers={"Origin": ORIGIN},
            )

        assert response.status_code == 200
        body = response.json()
        serialised = response.text
        assert "owner_id" not in serialised
        assert "Internal staging embed" not in serialised
        assert widget["id"] not in serialised
        assert ORIGIN not in serialised, "the allowlist maps the customer's domains"
        assert set(body) == {"widget_id", "appearance", "disclaimer", "max_messages"}

    async def test_safety_options_cannot_be_sent_at_all(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Request X 3: configuration must not disable citations, grounding,
        safety controls or the disclaimer.

        Enforced by absence rather than by a check. There is no
        `show_citations` field and no `disclaimer` field, and `extra="forbid"`
        turns an attempt to invent one into a 422. A reviewer asking "can a
        customer turn citations off" has a one-word answer with a test behind
        it.
        """
        async with widget_client as client:
            response = await client.post(
                "/api/v1/widgets",
                json={
                    "name": "Customer site",
                    "allowed_origins": [ORIGIN],
                    "appearance": {
                        "theme": "dark",
                        "disclaimer": "",
                        "show_citations": False,
                        "grounding": "off",
                    },
                },
                headers=auth_headers(OWNER),
            )

        assert response.status_code == 422
        fields = {f["field"] for f in response.json()["error"]["details"]["fields"]}
        assert fields == {
            "appearance.disclaimer",
            "appearance.show_citations",
            "appearance.grounding",
        }

    async def test_the_platform_disclaimer_is_always_sent(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            response = await client.get(
                f"/api/v1/widget/{widget['public_id']}/config", headers={"Origin": ORIGIN}
            )

        body = response.json()
        assert "cannot access your account" in body["disclaimer"]
        assert "make transactions" in body["disclaimer"]

    async def test_an_unknown_widget_is_a_404(  # type: ignore[no-untyped-def]
        self, widget_client
    ) -> None:
        async with widget_client as client:
            response = await client.get(
                "/api/v1/widget/aaaaaaaaaaaaaaaaaaaaaaaa/config", headers={"Origin": ORIGIN}
            )

        assert response.status_code == 404

    async def test_a_revoked_widget_is_indistinguishable_from_an_unknown_one(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Enumeration must not separate "this tenant disabled it" from
        "nobody ever registered it"."""
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            await client.delete(f"/api/v1/widgets/{widget['id']}", headers=auth_headers(OWNER))

            revoked = await client.get(
                f"/api/v1/widget/{widget['public_id']}/config", headers={"Origin": ORIGIN}
            )
            unknown = await client.get(
                "/api/v1/widget/zzzzzzzzzzzzzzzzzzzzzzzz/config", headers={"Origin": ORIGIN}
            )

        assert revoked.status_code == unknown.status_code == 404
        assert revoked.json()["error"]["code"] == unknown.json()["error"]["code"]
        assert revoked.json()["error"]["message"] == unknown.json()["error"]["message"]


class TestOrigin:
    async def test_an_unregistered_origin_cannot_open_a_session(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            response = await open_session(
                client, widget["public_id"], origin="https://attacker.example"
            )

        assert response.status_code == 404

    async def test_a_sibling_domain_does_not_match_by_prefix(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """`https://customer.example.com.evil.test` must not match.

        Suffix and prefix matching are the two ways origin allowlists usually
        fail. Neither is implemented, and this is the test that says so.
        """
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            for hostile in (
                "https://customer.example.com.evil.test",
                "https://evil.test/?x=https://customer.example.com",
                "http://customer.example.com",
            ):
                response = await open_session(client, widget["public_id"], origin=hostile)
                assert response.status_code == 404, hostile

    async def test_the_refusal_does_not_name_the_allowed_origins(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Otherwise one public id yields the customer's staging hostnames."""
        async with widget_client as client:
            widget = await register_widget(
                client,
                auth_headers(OWNER),
                allowed_origins=[ORIGIN, "https://staging-internal.example.com"],
            )
            response = await open_session(
                client, widget["public_id"], origin="https://attacker.example"
            )

        assert "staging-internal" not in response.text


class TestSession:
    async def test_a_session_opens_from_an_allowed_origin(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            response = await open_session(client, widget["public_id"])

        assert response.status_code == 201
        body = response.json()
        assert body["token"]
        assert body["expires_in"] == 1800
        assert body["config"]["widget_id"] == widget["public_id"]

    async def test_two_sessions_on_one_widget_are_separate_tenants(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """The core isolation claim, stated as a property of the tokens.

        Each session gets its own synthetic user, so every `owner_id`
        predicate already in the application separates two visitors with no
        new mechanism involved. `TestTenantIsolation` proves the consequence;
        this proves the premise.
        """
        import jwt

        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            first = (await open_session(client, widget["public_id"])).json()["token"]
            second = (await open_session(client, widget["public_id"])).json()["token"]

        claims_a = jwt.decode(first, WIDGET_SECRET, algorithms=["HS256"], issuer="aura:widget")
        claims_b = jwt.decode(second, WIDGET_SECRET, algorithms=["HS256"], issuer="aura:widget")
        assert claims_a["sub"] != claims_b["sub"]
        assert claims_a["wid"] == claims_b["wid"] == widget["public_id"]

    async def test_the_token_carries_no_tenant_identifier(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Request X 5.10. Nothing in the token names the owning tenant, so
        nothing downstream can be tempted to trust it as proof of ownership."""
        import jwt

        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            token = (await open_session(client, widget["public_id"])).json()["token"]

        claims = jwt.decode(token, WIDGET_SECRET, algorithms=["HS256"], issuer="aura:widget")
        assert set(claims) == {"iss", "sub", "wid", "scp", "iat", "exp", "jti"}
        assert OWNER not in str(claims)

    async def test_the_widget_boundary_is_absent_when_unconfigured(  # type: ignore[no-untyped-def]
        self, app_client_factory, test_settings, auth_headers
    ) -> None:
        """No secret, no feature. 404 rather than 503: an unconfigured
        deployment should not advertise a disabled boundary to a prober."""
        async with app_client_factory(settings=test_settings) as client:
            widget = await register_widget(client, auth_headers(OWNER))
            response = await open_session(client, widget["public_id"])

        assert response.status_code == 404


# --------------------------------------------------------------------------- #
# Asking real questions
# --------------------------------------------------------------------------- #


async def session_headers(client, public_id):  # type: ignore[no-untyped-def]
    token = (await open_session(client, public_id)).json()["token"]
    return {"Authorization": f"Bearer {token}", "Origin": ORIGIN}


async def start_thread(client, public_id, headers):  # type: ignore[no-untyped-def]
    response = await client.post(f"/api/v1/widget/{public_id}/conversations", headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


class TestAskingRealQuestions:
    """The widget must reach the real assistant, not a parallel one."""

    async def test_a_widget_question_returns_a_grounded_cited_answer(  # type: ignore[no-untyped-def]
        self, widget_client, widget_settings, auth_headers, db_session
    ) -> None:
        """The headline claim of this phase, end to end.

        The corpus belongs to the widget's owner. The conversation belongs to
        the anonymous visitor. The answer comes back with claims and citations
        from the owner's documents.
        """
        from tests.fixtures.answer_corpus import MULTIPART_DOCUMENTS
        from tests.fixtures.loader import load_synthetic_corpus

        await load_synthetic_corpus(
            db_session,
            widget_settings,
            subject=OWNER,
            issuer=TEST_ISSUER,
            documents=MULTIPART_DOCUMENTS,
        )
        await db_session.commit()

        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            headers = await session_headers(client, widget["public_id"])
            conversation_id = await start_thread(client, widget["public_id"], headers)

            response = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations/{conversation_id}/messages",
                json={"question": "What is the annual fee?"},
                headers=headers,
            )

        assert response.status_code == 201, response.text
        answer = response.json()["assistant_message"]["response"]
        assert answer["status"] == "completed"
        assert answer["answer"] is not None
        claims = answer["answer"]["claims"]
        assert claims, "a completed answer with no claims is not grounded"
        assert all(claim["citations"] for claim in claims), "every claim must be cited"

    async def test_an_account_question_is_handed_off_not_answered(  # type: ignore[no-untyped-def]
        self, widget_client, widget_settings, auth_headers, db_session
    ) -> None:
        """The scope refusal has to survive the trip through the widget.

        A public widget on a bank's marketing page is precisely where someone
        asks for their balance. Answering would be the worst failure this
        product can have.
        """
        from tests.fixtures.answer_corpus import MULTIPART_DOCUMENTS
        from tests.fixtures.loader import load_synthetic_corpus

        await load_synthetic_corpus(
            db_session,
            widget_settings,
            subject=OWNER,
            issuer=TEST_ISSUER,
            documents=MULTIPART_DOCUMENTS,
        )
        await db_session.commit()

        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            headers = await session_headers(client, widget["public_id"])
            conversation_id = await start_thread(client, widget["public_id"], headers)

            response = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations/{conversation_id}/messages",
                json={"question": "What is my account balance?"},
                headers=headers,
            )

        body = response.json()["assistant_message"]
        assert body["intent"] == "account_handoff"
        assert body["response"]["answer"] is None

    async def test_a_question_with_no_evidence_abstains(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Nothing indexed for this tenant, so there is nothing to say.

        Deliberately run against a widget whose owner has no corpus at all --
        AUra's actual situation with AU Bank today. The widget must decline
        rather than improvise.
        """
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            headers = await session_headers(client, widget["public_id"])
            conversation_id = await start_thread(client, widget["public_id"], headers)

            response = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations/{conversation_id}/messages",
                json={"question": "What is the minimum balance on a savings account?"},
                headers=headers,
            )

        body = response.json()["assistant_message"]
        assert body["status"] in {"insufficient_evidence", "refused", "completed"}
        response_payload = body["response"]
        if response_payload["answer"] is not None:
            assert not response_payload["answer"]["claims"], (
                "an empty corpus produced a claim, which means it came from "
                "somewhere other than a document"
            )

    async def test_a_credential_in_a_question_is_refused_and_not_stored(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Same protection as the first-party route, because it is the same
        code: `run_turn` redacts before the row is written."""
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            headers = await session_headers(client, widget["public_id"])
            conversation_id = await start_thread(client, widget["public_id"], headers)

            response = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations/{conversation_id}/messages",
                json={"question": "My OTP is 456123, is that right?"},
                headers=headers,
            )

        stored = response.json()["user_message"]["content"]
        assert "456123" not in stored, "the OTP reached the database"

    async def test_follow_up_context_works_in_the_widget(  # type: ignore[no-untyped-def]
        self, widget_client, widget_settings, auth_headers, db_session
    ) -> None:
        """Multi-turn is the thing a chat widget is for."""
        from tests.fixtures.answer_corpus import MULTIPART_DOCUMENTS
        from tests.fixtures.loader import load_synthetic_corpus

        await load_synthetic_corpus(
            db_session,
            widget_settings,
            subject=OWNER,
            issuer=TEST_ISSUER,
            documents=MULTIPART_DOCUMENTS,
        )
        await db_session.commit()

        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            headers = await session_headers(client, widget["public_id"])
            conversation_id = await start_thread(client, widget["public_id"], headers)
            url = f"/api/v1/widget/{widget['public_id']}/conversations/{conversation_id}/messages"

            await client.post(
                url, json={"question": "Tell me about the debit card."}, headers=headers
            )
            second = await client.post(
                url, json={"question": "What is its annual fee?"}, headers=headers
            )

        assert second.status_code == 201
        assert second.json()["conversation"]["message_count"] == 4

    async def test_a_retried_submission_does_not_ask_twice(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Idempotency carries over from `run_turn` unchanged."""
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            headers = await session_headers(client, widget["public_id"])
            conversation_id = await start_thread(client, widget["public_id"], headers)
            url = f"/api/v1/widget/{widget['public_id']}/conversations/{conversation_id}/messages"
            body = {"question": "What is the annual fee?", "client_message_id": "abc-123"}

            first = await client.post(url, json=body, headers=headers)
            second = await client.post(url, json=body, headers=headers)

        assert first.status_code == 201
        assert second.status_code == 200
        assert second.json()["idempotent_replay"] is True
        assert second.json()["conversation"]["message_count"] == 2
