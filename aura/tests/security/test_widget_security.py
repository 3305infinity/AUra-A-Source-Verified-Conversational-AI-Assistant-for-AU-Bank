"""The widget boundary under attack.

Every test here is written from the position of someone who has a widget id —
which is public, printed in the HTML of any page that embeds it, and therefore
must be assumed to be in hostile hands from the moment it is created.

The question each test asks is not "does the happy path work" but "what does
holding this string let someone do". The answer is meant to be: open an
anonymous, rate-limited, short-lived session scoped to a throwaway tenant, and
nothing else.
"""

from __future__ import annotations

import time

import jwt
import pytest

from app.services.widget.tokens import SCOPE_ASK, SCOPE_FEEDBACK
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = [requires_db]

OWNER = "user_widget_sec_owner"
VICTIM = "user_widget_sec_victim"
ORIGIN = "https://customer.example.com"
WIDGET_SECRET = "widget-test-secret-at-least-32-characters-long"


@pytest.fixture
def widget_settings(test_settings):  # type: ignore[no-untyped-def]
    return test_settings.model_copy(
        update={
            "widget_session_secret": WIDGET_SECRET,
            "widget_require_origin": True,
            "answer_provider": "extractive",
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
        }
    )


@pytest.fixture
def widget_client(app_client_factory, widget_settings):  # type: ignore[no-untyped-def]
    return app_client_factory(settings=widget_settings)


async def register_widget(client, headers, **overrides):  # type: ignore[no-untyped-def]
    body = {"name": "Customer site", "allowed_origins": [ORIGIN]} | overrides
    response = await client.post("/api/v1/widgets", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


async def session_headers(client, public_id):  # type: ignore[no-untyped-def]
    response = await client.post(f"/api/v1/widget/{public_id}/session", headers={"Origin": ORIGIN})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['token']}", "Origin": ORIGIN}


async def start_thread(client, public_id, headers):  # type: ignore[no-untyped-def]
    response = await client.post(f"/api/v1/widget/{public_id}/conversations", headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


# --------------------------------------------------------------------------- #
# Tenant isolation
# --------------------------------------------------------------------------- #


class TestTenantIsolation:
    async def test_one_visitor_cannot_read_anothers_conversation(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Two sessions on the SAME widget are two tenants.

        This is the isolation that a naive implementation gets wrong: if every
        visitor to one embed shared a tenant, any visitor could read every
        other visitor's banking questions by guessing a conversation id.
        """
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            alice = await session_headers(client, widget["public_id"])
            bob = await session_headers(client, widget["public_id"])

            alice_thread = await start_thread(client, widget["public_id"], alice)

            stolen = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations/{alice_thread}/messages",
                json={"question": "What is the annual fee?"},
                headers=bob,
            )

        assert stolen.status_code == 404

    async def test_a_visitor_cannot_reach_the_widget_owners_conversations(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """The owner's own signed-in threads are a different tenant again."""
        async with widget_client as client:
            owner_headers = auth_headers(OWNER)
            owned = await client.post(
                "/api/v1/conversations", json={"title": "Private"}, headers=owner_headers
            )
            owner_thread = owned.json()["id"]

            widget = await register_widget(client, owner_headers)
            visitor = await session_headers(client, widget["public_id"])

            response = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations/{owner_thread}/messages",
                json={"question": "What is the annual fee?"},
                headers=visitor,
            )

        assert response.status_code == 404

    async def test_a_session_token_cannot_be_replayed_against_another_widget(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """A token minted on a permissive widget must not work on a stricter one.

        Both widgets here belong to different tenants, so without the check in
        `get_widget_context` a session opened on one tenant's embed would read
        the other tenant's corpus.
        """
        async with widget_client as client:
            mine = await register_widget(client, auth_headers(OWNER))
            theirs = await register_widget(client, auth_headers(VICTIM))

            token = await session_headers(client, mine["public_id"])
            response = await client.post(
                f"/api/v1/widget/{theirs['public_id']}/conversations", headers=token
            )

        assert response.status_code == 401

    async def test_feedback_cannot_be_attached_to_another_visitors_answer(  # type: ignore[no-untyped-def]
        self, widget_client, widget_settings, auth_headers, db_session
    ) -> None:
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
            alice = await session_headers(client, widget["public_id"])
            bob = await session_headers(client, widget["public_id"])

            thread = await start_thread(client, widget["public_id"], alice)
            turn = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations/{thread}/messages",
                json={"question": "What is the annual fee?"},
                headers=alice,
            )
            message_id = turn.json()["assistant_message"]["id"]

            response = await client.put(
                f"/api/v1/widget/{widget['public_id']}/messages/{message_id}/feedback",
                json={"rating": "not_helpful"},
                headers=bob,
            )

        assert response.status_code == 404


# --------------------------------------------------------------------------- #
# Privilege
# --------------------------------------------------------------------------- #


class TestWidgetSessionsCannotEscalate:
    @pytest.mark.parametrize(
        "method,path",
        [
            ("GET", "/api/v1/conversations"),
            ("POST", "/api/v1/conversations"),
            ("GET", "/api/v1/widgets"),
            ("GET", "/api/v1/analytics/answers"),
            ("GET", "/api/v1/admin/analytics/answers"),
            ("GET", "/api/v1/admin/feedback/summary"),
            ("GET", "/api/v1/sources"),
            ("GET", "/api/v1/documents"),
            ("POST", "/api/v1/answers"),
            ("POST", "/api/v1/assistant/query"),
            ("GET", "/api/v1/feedback/summary"),
        ],
    )
    async def test_a_widget_token_is_not_accepted_on_a_first_party_route(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers, method, path
    ) -> None:
        """Request X 5.4 and 5.5, enumerated rather than argued.

        A widget session token is not a Clerk token, and `get_identity` only
        verifies Clerk tokens. Every first-party route resolves its tenant
        through that one dependency, so the refusal is structural: there is no
        route-by-route check that could have been forgotten on one of these.
        """
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            headers = await session_headers(client, widget["public_id"])
            # Strip Origin so this is plainly a token question, not a CORS one.
            headers.pop("Origin")

            response = await client.request(method, path, headers=headers, json={})

        assert response.status_code in {
            401,
            403,
        }, f"{method} {path} accepted a widget session token"

    async def test_the_default_deny_rejects_a_widget_issuer_identity(  # type: ignore[no-untyped-def]
        self, widget_client, make_token
    ) -> None:
        """Belt and braces for the case the structural defence does not cover.

        If a future change teaches `get_identity` about widget tokens, every
        first-party route opens at once. `reject_widget_identity` is what stops
        that, and this test is what stops the function being deleted as
        unreachable.
        """
        from app.core.auth import AuthenticatedIdentity
        from app.core.errors import AuthenticationError
        from app.dependencies.auth import reject_widget_identity

        widget_identity = AuthenticatedIdentity(
            issuer="aura:widget-session", subject="pub-id:session-id"
        )
        with pytest.raises(AuthenticationError):
            reject_widget_identity(widget_identity)

        # A normal identity passes straight through.
        reject_widget_identity(AuthenticatedIdentity(issuer=TEST_ISSUER, subject="user_x"))

    async def test_the_issuer_constant_matches_the_token_module(  # type: ignore[no-untyped-def]
        self,
    ) -> None:
        """The constant is duplicated to avoid an import cycle. Pin the two."""
        from app.dependencies.auth import _WIDGET_IDENTITY_ISSUER
        from app.services.widget.tokens import WIDGET_IDENTITY_ISSUER

        assert _WIDGET_IDENTITY_ISSUER == WIDGET_IDENTITY_ISSUER


# --------------------------------------------------------------------------- #
# Token handling
# --------------------------------------------------------------------------- #


class TestTokens:
    async def test_an_expired_session_is_refused(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            expired = jwt.encode(
                {
                    "iss": "aura:widget",
                    "sub": "session-abc",
                    "wid": widget["public_id"],
                    "scp": ["widget:ask"],
                    "iat": int(time.time()) - 7200,
                    "exp": int(time.time()) - 3600,
                },
                WIDGET_SECRET,
                algorithm="HS256",
            )
            response = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations",
                headers={"Authorization": f"Bearer {expired}", "Origin": ORIGIN},
            )

        assert response.status_code == 401
        # The widget renews on this code rather than showing an error, so it
        # has to be distinguishable from a token that was never valid.
        assert response.json()["error"]["code"] == "auth_expired_token"

    async def test_a_token_signed_with_the_wrong_key_is_refused(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            forged = jwt.encode(
                {
                    "iss": "aura:widget",
                    "sub": "session-abc",
                    "wid": widget["public_id"],
                    "scp": ["widget:ask"],
                    "iat": int(time.time()),
                    "exp": int(time.time()) + 3600,
                },
                "not-the-real-secret-but-long-enough-to-sign",
                algorithm="HS256",
            )
            response = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations",
                headers={"Authorization": f"Bearer {forged}", "Origin": ORIGIN},
            )

        assert response.status_code == 401

    async def test_an_unsigned_token_is_refused(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """`alg: none`. Pinning the algorithm list is what blocks it."""
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            unsigned = jwt.encode(
                {
                    "iss": "aura:widget",
                    "sub": "session-abc",
                    "wid": widget["public_id"],
                    "scp": ["widget:ask"],
                    "iat": int(time.time()),
                    "exp": int(time.time()) + 3600,
                },
                key="",
                algorithm="none",
            )
            response = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations",
                headers={"Authorization": f"Bearer {unsigned}", "Origin": ORIGIN},
            )

        assert response.status_code == 401

    async def test_a_clerk_token_is_not_accepted_as_a_widget_session(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """The boundary refuses to confuse the two directions as well."""
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            headers = auth_headers(OWNER) | {"Origin": ORIGIN}
            response = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations", headers=headers
            )

        assert response.status_code == 401


# --------------------------------------------------------------------------- #
# Malicious configuration
# --------------------------------------------------------------------------- #


class TestMaliciousConfiguration:
    @pytest.mark.parametrize(
        "field,value",
        [
            ("accent_colour", "#000; } body { display: none } .x {"),
            ("accent_colour", "red"),
            ("accent_colour", "url(javascript:alert(1))"),
            ("logo_url", "javascript:alert(1)"),
            ("logo_url", "data:image/svg+xml,<svg onload=alert(1)>"),
            ("launcher_icon_url", "http://insecure.example/x.png"),
        ],
    )
    async def test_unsafe_appearance_values_are_refused(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers, field, value
    ) -> None:
        """These land in a stylesheet and an `img src` on a customer's page."""
        async with widget_client as client:
            response = await client.post(
                "/api/v1/widgets",
                json={
                    "name": "x",
                    "allowed_origins": [ORIGIN],
                    "appearance": {field: value},
                },
                headers=auth_headers(OWNER),
            )

        assert response.status_code == 422, f"{field}={value!r} was accepted"

    async def test_markup_in_a_text_field_survives_only_as_text(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """The API stores it verbatim; the widget renders with `textContent`.

        Rejecting angle brackets outright would be the wrong fix -- "AU Bank
        <Savings>" is a legitimate thing to type -- so the defence is at the
        render site, and this test records that the API does not pretend to
        sanitise. The widget-side test is
        `packages/widget/src/__tests__/render.test.ts`.
        """
        payload = "<img src=x onerror=alert(1)>"
        async with widget_client as client:
            widget = await register_widget(
                client,
                auth_headers(OWNER),
                appearance={"welcome_message": payload},
            )
            config = await client.get(
                f"/api/v1/widget/{widget['public_id']}/config", headers={"Origin": ORIGIN}
            )

        assert config.json()["appearance"]["welcome_message"] == payload

    async def test_control_characters_are_refused(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            response = await client.post(
                "/api/v1/widgets",
                json={
                    "name": "x",
                    "allowed_origins": [ORIGIN],
                    "appearance": {"assistant_name": "AUra\u0000\u001b[31m"},
                },
                headers=auth_headers(OWNER),
            )

        assert response.status_code == 422


# --------------------------------------------------------------------------- #
# CORS
# --------------------------------------------------------------------------- #


class TestCors:
    async def test_a_preflight_from_an_allowed_origin_is_answered(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            response = await client.request(
                "OPTIONS",
                f"/api/v1/widget/{widget['public_id']}/session",
                headers={
                    "Origin": ORIGIN,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "authorization,content-type",
                },
            )

        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == ORIGIN
        assert "Origin" in response.headers["vary"]

    async def test_a_preflight_from_an_unregistered_origin_gets_no_allow_header(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            response = await client.request(
                "OPTIONS",
                f"/api/v1/widget/{widget['public_id']}/session",
                headers={
                    "Origin": "https://attacker.example",
                    "Access-Control-Request-Method": "POST",
                },
            )

        # 200 with no allow header: the browser blocks it, and the status code
        # does not become an enumeration oracle.
        assert response.status_code == 200
        assert "access-control-allow-origin" not in response.headers

    async def test_credentials_are_never_allowed(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """Echoed origin plus credentials is the classic reflective-CORS hole.

        The widget carries a bearer token in a header, so there is nothing for
        the browser to attach and no reason to send this header at all.
        """
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            preflight = await client.request(
                "OPTIONS",
                f"/api/v1/widget/{widget['public_id']}/session",
                headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"},
            )
            actual = await client.post(
                f"/api/v1/widget/{widget['public_id']}/session", headers={"Origin": ORIGIN}
            )

        assert "access-control-allow-credentials" not in preflight.headers
        assert "access-control-allow-credentials" not in actual.headers

    async def test_a_wildcard_is_never_sent(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            response = await client.post(
                f"/api/v1/widget/{widget['public_id']}/session", headers={"Origin": ORIGIN}
            )

        assert response.headers.get("access-control-allow-origin") != "*"

    async def test_first_party_paths_are_untouched_by_the_widget_middleware(  # type: ignore[no-untyped-def]
        self, widget_client, auth_headers
    ) -> None:
        """The widget middleware must not change the first-party app's CORS."""
        async with widget_client as client:
            response = await client.get(
                "/api/v1/conversations",
                headers=auth_headers(OWNER) | {"Origin": "http://localhost:5173"},
            )

        assert response.status_code == 200
        # Served by the global CORSMiddleware, which does allow credentials.
        assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"


# --------------------------------------------------------------------------- #
# Rate limiting
# --------------------------------------------------------------------------- #


class TestRateLimiting:
    async def test_session_creation_is_rate_limited(  # type: ignore[no-untyped-def]
        self, app_client_factory, widget_settings, auth_headers
    ) -> None:
        """Request V left rate limiting unimplemented; the widget is anonymous
        and internet-facing, so this boundary could not ship without it.

        The limit is lowered here rather than hammering the default, so the
        test is fast and deterministic. The mechanism under test is the real
        one -- only the configured number changes.
        """
        settings = widget_settings.model_copy(update={"rate_limit_session_per_minute": 3})
        async with app_client_factory(settings=settings) as client:
            widget = await register_widget(client, auth_headers(OWNER))
            codes = [
                (
                    await client.post(
                        f"/api/v1/widget/{widget['public_id']}/session",
                        headers={"Origin": ORIGIN},
                    )
                ).status_code
                for _ in range(8)
            ]

        assert 429 in codes, f"no request was refused: {codes}"
        assert codes[0] == 201, "the first request should succeed"

    async def test_a_refusal_carries_retry_after(  # type: ignore[no-untyped-def]
        self, app_client_factory, widget_settings, auth_headers
    ) -> None:
        """A client that does not know when to come back spins or gives up."""
        settings = widget_settings.model_copy(update={"rate_limit_session_per_minute": 2})
        async with app_client_factory(settings=settings) as client:
            widget = await register_widget(client, auth_headers(OWNER))
            last = None
            for _ in range(10):
                last = await client.post(
                    f"/api/v1/widget/{widget['public_id']}/session",
                    headers={"Origin": ORIGIN},
                )
                if last.status_code == 429:
                    break

        assert last is not None
        assert last.status_code == 429
        assert int(last.headers["retry-after"]) >= 1
        assert last.json()["error"]["code"] == "rate_limited"

    async def test_the_refusal_does_not_describe_the_limit(  # type: ignore[no-untyped-def]
        self, app_client_factory, widget_settings, auth_headers
    ) -> None:
        """Naming the ceiling and the remaining allowance maps the limiter."""
        settings = widget_settings.model_copy(update={"rate_limit_session_per_minute": 2})
        async with app_client_factory(settings=settings) as client:
            widget = await register_widget(client, auth_headers(OWNER))
            last = None
            for _ in range(10):
                last = await client.post(
                    f"/api/v1/widget/{widget['public_id']}/session",
                    headers={"Origin": ORIGIN},
                )
                if last.status_code == 429:
                    break

        assert last is not None
        assert "2" not in last.json()["error"]["message"]
        assert "per minute" not in last.json()["error"]["message"].lower()


# --------------------------------------------------------------------------- #
# Scopes
# --------------------------------------------------------------------------- #


class TestScopesAreNarrowerThanTheSession:
    """A token's scopes have to mean something.

    `require(SCOPE_ASK)` used to live in the shared `get_widget_context`
    dependency, which made the split cosmetic: a token issued with only
    `feedback` was refused at the feedback route too, so a narrower token was
    not expressible. Each route now states what it needs, and these tests pin
    both halves -- the refusal and the permission.
    """

    @staticmethod
    def _token(settings, widget_id, scopes):  # type: ignore[no-untyped-def]
        from app.services.widget.tokens import issue_session_token

        token, _session = issue_session_token(settings, widget_id, scopes=scopes)
        return token

    async def test_a_feedback_only_token_cannot_ask_a_question(  # type: ignore[no-untyped-def]
        self, widget_client, widget_settings, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            token = self._token(widget_settings, widget["public_id"], (SCOPE_FEEDBACK,))

            refused = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations",
                headers={"Authorization": f"Bearer {token}", "Origin": ORIGIN},
            )

        assert refused.status_code == 403, refused.text

    async def test_an_ask_only_token_cannot_submit_feedback(  # type: ignore[no-untyped-def]
        self, widget_client, widget_settings, auth_headers
    ) -> None:
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            full = await session_headers(client, widget["public_id"])
            thread = await start_thread(client, widget["public_id"], full)
            turn = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations/{thread}/messages",
                json={"question": "What is the annual fee?"},
                headers=full,
            )
            assert turn.status_code == 201, turn.text
            message_id = turn.json()["assistant_message"]["id"]

            token = self._token(widget_settings, widget["public_id"], (SCOPE_ASK,))
            refused = await client.put(
                f"/api/v1/widget/{widget['public_id']}/messages/{message_id}/feedback",
                json={"rating": "helpful"},
                headers={"Authorization": f"Bearer {token}", "Origin": ORIGIN},
            )

        assert refused.status_code == 403, refused.text

    async def test_a_feedback_only_token_can_still_submit_feedback(  # type: ignore[no-untyped-def]
        self, widget_client, widget_settings, auth_headers
    ) -> None:
        """The other half: the narrow token must actually work for its scope."""
        async with widget_client as client:
            widget = await register_widget(client, auth_headers(OWNER))
            full = await session_headers(client, widget["public_id"])
            thread = await start_thread(client, widget["public_id"], full)
            turn = await client.post(
                f"/api/v1/widget/{widget['public_id']}/conversations/{thread}/messages",
                json={"question": "What is the annual fee?"},
                headers=full,
            )
            message_id = turn.json()["assistant_message"]["id"]

            # A different session, so this is not the thread's own tenant --
            # which is why it is a 404 rather than a 403: the scope passed and
            # the ownership check is what refused it.
            token = self._token(widget_settings, widget["public_id"], (SCOPE_FEEDBACK,))
            attempted = await client.put(
                f"/api/v1/widget/{widget['public_id']}/messages/{message_id}/feedback",
                json={"rating": "helpful"},
                headers={"Authorization": f"Bearer {token}", "Origin": ORIGIN},
            )

        assert attempted.status_code == 404, attempted.text
