"""Tenancy, identity and failure handling for persistent conversations.

A conversation is the most personal thing AUra stores: it is a record of what
one named person asked their bank. This file asserts the properties that have
to hold regardless of what the frontend sends.

* Identity comes from a verified token and from nowhere else. A body field, a
  header or a query parameter claiming to be someone is not evidence.
* One tenant cannot read, rename, archive, delete or write into another
  tenant's thread, and cannot learn that it exists.
* The tenant boundary is enforced by PostgreSQL as well as by the queries, so
  a future handler that forgets a `WHERE owner_id =` still cannot cross it.
* A failed submission leaves no orphan question behind.
* Questions, answers and tokens do not reach a log.
* The test-auth override stays out of production.

All content is synthetic.
"""

from __future__ import annotations

import contextlib
import sys
import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.db.models import Conversation, ConversationMessage, MessageRole, User
from tests.conftest import TEST_ISSUER, requires_db

pytestmark = [requires_db]

CONVERSATIONS = "/api/v1/conversations"

ALICE = "user_conv_sec_alice"
BOB = "user_conv_sec_bob"


async def _open(client, headers, **body):  # type: ignore[no-untyped-def]
    response = await client.post(CONVERSATIONS, json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def alice(auth_headers):  # type: ignore[no-untyped-def]
    return auth_headers(ALICE)


@pytest.fixture
def bob(auth_headers):  # type: ignore[no-untyped-def]
    return auth_headers(BOB)


# --------------------------------------------------------------------------- #
# Who is asking
# --------------------------------------------------------------------------- #


class TestTokenVerification:
    """Every rejection a Clerk token can earn, on a conversation route.

    These are the same checks `tests/security/test_authentication.py` makes on
    the rest of the API. They are repeated here because the conversation
    routes are new surface, and "the middleware covers it" is an assumption
    worth re-testing per route group rather than inheriting.
    """

    @pytest.mark.parametrize(
        ("label", "kwargs"),
        [
            ("expired", {"expires_in": -60}),
            ("wrong issuer", {"issuer": "https://attacker.invalid"}),
            ("no subject", {"include_sub": False}),
            ("unknown signing key", {"kid": "not-a-known-kid"}),
        ],
    )
    async def test_a_bad_token_cannot_list_conversations(  # type: ignore[no-untyped-def]
        self, app_client, auth_headers, label: str, kwargs: dict
    ) -> None:
        response = await app_client.get(CONVERSATIONS, headers=auth_headers(ALICE, **kwargs))

        assert response.status_code == 401, f"{label} token was accepted: {response.text}"

    async def test_an_expired_token_cannot_reopen_a_thread_it_once_owned(  # type: ignore[no-untyped-def]
        self, app_client, auth_headers, alice
    ) -> None:
        """Expiry is not a formality — the session genuinely ends.

        The interesting case is not an unknown user with a stale token, it is
        the *right* user with a stale token. Having created the thread while
        signed in must not keep it readable afterwards.
        """
        created = await _open(app_client, alice, title="Alice's thread")

        stale = auth_headers(ALICE, expires_in=-60)
        response = await app_client.get(f"{CONVERSATIONS}/{created['id']}", headers=stale)

        assert response.status_code == 401

    @pytest.mark.parametrize(
        "header",
        [
            {"Authorization": "Bearer"},
            {"Authorization": "Bearer "},
            {"Authorization": "Basic dXNlcjpwYXNz"},
            {"Authorization": "Bearer not.a.jwt"},
            {"Authorization": f"Token {ALICE}"},
        ],
    )
    async def test_a_malformed_authorization_header_is_refused(  # type: ignore[no-untyped-def]
        self, app_client, header: dict
    ) -> None:
        response = await app_client.get(CONVERSATIONS, headers=header)

        assert response.status_code == 401

    async def test_an_unsigned_token_is_refused(self, app_client) -> None:  # type: ignore[no-untyped-def]
        """`alg: none` is the classic forgery; it must not be a shortcut."""
        import jwt

        forged = jwt.encode(
            {"iss": TEST_ISSUER, "sub": ALICE, "exp": 9_999_999_999},
            key="",
            algorithm="none",
        )

        response = await app_client.get(
            CONVERSATIONS, headers={"Authorization": f"Bearer {forged}"}
        )

        assert response.status_code == 401


class TestIdentityIsNeverTakenFromTheBrowser:
    async def test_a_body_claiming_another_owner_does_not_change_the_owner(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ) -> None:
        """Rejected outright, rather than quietly ignored.

        The schemas forbid unknown fields, so a client that believes it can
        choose an owner gets a 422 and learns it cannot, instead of silently
        getting a conversation under its own name and assuming otherwise.
        """
        for field in ("owner_id", "user_id", "tenant_id", "subject"):
            response = await app_client.post(
                CONVERSATIONS,
                json={"title": "Impersonation attempt", field: str(uuid.uuid4())},
                headers=bob,
            )
            assert response.status_code == 422, f"{field} was accepted: {response.text}"

        # Nothing was created under anyone's name.
        listing = await app_client.get(CONVERSATIONS, headers=alice)
        assert listing.json()["total"] == 0

    async def test_headers_claiming_another_identity_are_ignored(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ) -> None:
        """Only the Bearer token decides. Side-channel headers are noise."""
        spoofed = dict(bob)
        spoofed.update(
            {
                "X-Owner-Id": ALICE,
                "X-User-Id": ALICE,
                "X-Aura-Subject": ALICE,
            }
        )

        created = await app_client.post(
            CONVERSATIONS, json={"title": "Bob's thread"}, headers=spoofed
        )
        assert created.status_code == 201

        # It belongs to Bob, whose token it was.
        assert (await app_client.get(CONVERSATIONS, headers=bob)).json()["total"] == 1
        assert (await app_client.get(CONVERSATIONS, headers=alice)).json()["total"] == 0


# --------------------------------------------------------------------------- #
# One tenant, one set of threads
# --------------------------------------------------------------------------- #


class TestCrossTenantAccess:
    async def test_bob_cannot_read_alices_thread(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ) -> None:
        created = await _open(app_client, alice, title="Alice's private thread")

        response = await app_client.get(f"{CONVERSATIONS}/{created['id']}", headers=bob)

        # 404, not 403: a 403 would confirm that the id names a real thread.
        assert response.status_code == 404
        assert "Alice" not in response.text

    async def test_bob_cannot_see_alices_thread_in_a_listing(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ) -> None:
        await _open(app_client, alice, title="Alice's private thread")
        await _open(app_client, bob, title="Bob's own thread")

        listing = (await app_client.get(CONVERSATIONS, headers=bob)).json()

        assert listing["total"] == 1
        assert [item["title"] for item in listing["items"]] == ["Bob's own thread"]

    async def test_bob_cannot_rename_alices_thread(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ) -> None:
        created = await _open(app_client, alice, title="Alice's private thread")

        response = await app_client.patch(
            f"{CONVERSATIONS}/{created['id']}", json={"title": "Owned by Bob"}, headers=bob
        )

        assert response.status_code == 404
        still = await app_client.get(f"{CONVERSATIONS}/{created['id']}", headers=alice)
        assert still.json()["conversation"]["title"] == "Alice's private thread"

    async def test_bob_cannot_archive_alices_thread(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ) -> None:
        created = await _open(app_client, alice, title="Alice's private thread")

        response = await app_client.patch(
            f"{CONVERSATIONS}/{created['id']}", json={"archived": True}, headers=bob
        )

        assert response.status_code == 404
        still = await app_client.get(f"{CONVERSATIONS}/{created['id']}", headers=alice)
        assert still.json()["conversation"]["archived_at"] is None

    async def test_bob_cannot_delete_alices_thread(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ) -> None:
        created = await _open(app_client, alice, title="Alice's private thread")

        response = await app_client.delete(f"{CONVERSATIONS}/{created['id']}", headers=bob)

        assert response.status_code == 404
        still = await app_client.get(f"{CONVERSATIONS}/{created['id']}", headers=alice)
        assert still.status_code == 200

    async def test_bob_cannot_post_a_message_into_alices_thread(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ) -> None:
        """The dangerous one: a write, not a read.

        Succeeding here would let one customer put words into another
        customer's record of what the bank told them.
        """
        created = await _open(app_client, alice, title="Alice's private thread")

        response = await app_client.post(
            f"{CONVERSATIONS}/{created['id']}/messages",
            json={"question": "What are the savings account charges?"},
            headers=bob,
        )

        assert response.status_code == 404
        detail = (await app_client.get(f"{CONVERSATIONS}/{created['id']}", headers=alice)).json()
        assert detail["messages"] == []
        assert detail["total_messages"] == 0

    async def test_bob_cannot_read_alices_messages_through_pagination(  # type: ignore[no-untyped-def]
        self, app_client, alice, bob
    ) -> None:
        """Paging parameters are not a way around the ownership filter."""
        created = await _open(app_client, alice, title="Alice's private thread")
        await app_client.post(
            f"{CONVERSATIONS}/{created['id']}/messages",
            json={"question": "What are the savings account charges?"},
            headers=alice,
        )

        response = await app_client.get(
            f"{CONVERSATIONS}/{created['id']}",
            params={"limit": 100, "offset": 0},
            headers=bob,
        )

        assert response.status_code == 404


class TestInvalidIdentifiers:
    @pytest.mark.parametrize(
        "bad",
        [
            "not-a-uuid",
            "../../etc/passwd",
            "1 OR 1=1",
            "00000000-0000-0000-0000-00000000000",  # one digit short
            "%00",
        ],
    )
    async def test_a_malformed_id_is_a_validation_error(  # type: ignore[no-untyped-def]
        self, app_client, alice, bad: str
    ) -> None:
        response = await app_client.get(f"{CONVERSATIONS}/{bad}", headers=alice)

        assert response.status_code in (404, 422), response.text
        assert "traceback" not in response.text.lower()

    async def test_a_well_formed_unknown_id_is_a_plain_404(  # type: ignore[no-untyped-def]
        self, app_client, alice
    ) -> None:
        response = await app_client.get(f"{CONVERSATIONS}/{uuid.uuid4()}", headers=alice)

        assert response.status_code == 404
        # The message must not distinguish "never existed" from "not yours".
        assert "owner" not in response.text.lower()


# --------------------------------------------------------------------------- #
# The database holds the line on its own
# --------------------------------------------------------------------------- #


class TestTenancyIsEnforcedBelowTheApplication:
    """The composite foreign key, tested directly.

    Query-level filtering is the first line and is covered above. These tests
    remove the application entirely and go at the tables, because the point of
    `fk_conversation_messages_conversation_owner` is to survive a handler that
    forgets its `WHERE`.
    """

    @pytest.fixture
    async def two_users(self, db_session):  # type: ignore[no-untyped-def]
        alice = User(auth_issuer=TEST_ISSUER, auth_subject=f"{ALICE}_db")
        bob = User(auth_issuer=TEST_ISSUER, auth_subject=f"{BOB}_db")
        db_session.add_all([alice, bob])
        await db_session.flush()
        return alice, bob

    async def test_a_message_cannot_be_attached_to_another_tenants_thread(  # type: ignore[no-untyped-def]
        self, db_session, two_users
    ) -> None:
        alice, bob = two_users
        thread = Conversation(owner_id=alice.id, title="Alice's thread")
        db_session.add(thread)
        await db_session.flush()

        db_session.add(
            ConversationMessage(
                conversation_id=thread.id,
                owner_id=bob.id,  # the lie
                role=MessageRole.USER,
                content="Smuggled into Alice's thread",
            )
        )

        with pytest.raises(IntegrityError) as caught:
            await db_session.flush()

        assert "fk_conversation_messages_conversation_owner" in str(caught.value)
        await db_session.rollback()

    async def test_an_existing_message_cannot_be_moved_to_another_tenant(  # type: ignore[no-untyped-def]
        self, db_session, two_users
    ) -> None:
        """Insertion is guarded; so is a later UPDATE."""
        alice, bob = two_users
        thread = Conversation(owner_id=alice.id, title="Alice's thread")
        db_session.add(thread)
        await db_session.flush()
        message = ConversationMessage(
            conversation_id=thread.id,
            owner_id=alice.id,
            role=MessageRole.USER,
            content="Alice's own question",
        )
        db_session.add(message)
        await db_session.flush()

        message.owner_id = bob.id

        with pytest.raises(IntegrityError):
            await db_session.flush()

        await db_session.rollback()

    async def test_a_thread_cannot_be_handed_to_another_tenant_under_its_messages(  # type: ignore[no-untyped-def]
        self, db_session, two_users
    ) -> None:
        """Re-owning the conversation would orphan its messages' composite FK."""
        alice, bob = two_users
        thread = Conversation(owner_id=alice.id, title="Alice's thread")
        db_session.add(thread)
        await db_session.flush()
        db_session.add(
            ConversationMessage(
                conversation_id=thread.id,
                owner_id=alice.id,
                role=MessageRole.USER,
                content="Alice's own question",
            )
        )
        await db_session.flush()

        thread.owner_id = bob.id

        with pytest.raises(IntegrityError):
            await db_session.flush()

        await db_session.rollback()


# --------------------------------------------------------------------------- #
# Failure
# --------------------------------------------------------------------------- #


class _ExplodingAssistant:
    """Stands in for a workflow that dies mid-run (a dropped DB connection,
    an embedding provider that raises, a bug). Not a workflow *refusal* —
    those are ordinary results and are stored."""

    def __init__(self, *_args, **_kwargs) -> None:  # type: ignore[no-untyped-def]
        pass

    async def run(self, *_args, **_kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("workflow exploded")


class TestFailedSubmissionsLeaveNothingBehind:
    async def test_a_crash_mid_submission_stores_no_question(  # type: ignore[no-untyped-def]
        self, app_client, alice, monkeypatch
    ) -> None:
        """The question row is written before the workflow runs. If the run
        then fails, that row must not survive — a thread showing a question
        with no answer reads as "the bank ignored me"."""
        # Patched on the turn service, not the route: answering moved there
        # in Request X so the widget and the first-party API share one path.
        # Patching the route would now patch nothing and the test would pass
        # without ever exercising a failure.
        import app.services.conversations.turns as route

        created = await _open(app_client, alice, title="Alice's thread")
        monkeypatch.setattr(route, "AssistantService", _ExplodingAssistant)

        with pytest.raises(RuntimeError, match="workflow exploded"):
            await app_client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What are the savings account charges?"},
                headers=alice,
            )

        monkeypatch.undo()
        detail = (await app_client.get(f"{CONVERSATIONS}/{created['id']}", headers=alice)).json()
        assert detail["messages"] == []
        assert detail["total_messages"] == 0

    async def test_a_crash_does_not_rename_the_thread(  # type: ignore[no-untyped-def]
        self, app_client, alice, monkeypatch
    ) -> None:
        """The title is derived from the first question in the same
        transaction, so it has to roll back with it."""
        import app.services.conversations.turns as route

        created = await _open(app_client, alice)
        assert created["title"] == "New conversation"
        monkeypatch.setattr(route, "AssistantService", _ExplodingAssistant)

        with pytest.raises(RuntimeError):
            await app_client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What are the savings account charges?"},
                headers=alice,
            )

        monkeypatch.undo()
        detail = (await app_client.get(f"{CONVERSATIONS}/{created['id']}", headers=alice)).json()
        assert detail["conversation"]["title"] == "New conversation"

    async def test_the_thread_still_works_after_a_crash(  # type: ignore[no-untyped-def]
        self, app_client, alice, monkeypatch
    ) -> None:
        """A failed submission is not allowed to poison the conversation."""
        import app.services.conversations.turns as route

        created = await _open(app_client, alice, title="Alice's thread")
        monkeypatch.setattr(route, "AssistantService", _ExplodingAssistant)
        with pytest.raises(RuntimeError):
            await app_client.post(
                f"{CONVERSATIONS}/{created['id']}/messages",
                json={"question": "What are the savings account charges?"},
                headers=alice,
            )
        monkeypatch.undo()

        retried = await app_client.post(
            f"{CONVERSATIONS}/{created['id']}/messages",
            json={"question": "What are the savings account charges?"},
            headers=alice,
        )

        assert retried.status_code == 201, retried.text
        detail = (await app_client.get(f"{CONVERSATIONS}/{created['id']}", headers=alice)).json()
        assert detail["total_messages"] == 2

    async def test_a_failed_submission_does_not_burn_its_idempotency_key(  # type: ignore[no-untyped-def]
        self, app_client, alice, monkeypatch
    ) -> None:
        """Rolling back has to release the key too, or a retry of a failed
        submission would be mistaken for a duplicate of a successful one."""
        import app.services.conversations.turns as route

        created = await _open(app_client, alice, title="Alice's thread")
        body = {
            "question": "What are the savings account charges?",
            "client_message_id": "retry-after-crash",
        }
        monkeypatch.setattr(route, "AssistantService", _ExplodingAssistant)
        with pytest.raises(RuntimeError):
            await app_client.post(
                f"{CONVERSATIONS}/{created['id']}/messages", json=body, headers=alice
            )
        monkeypatch.undo()

        retried = await app_client.post(
            f"{CONVERSATIONS}/{created['id']}/messages", json=body, headers=alice
        )

        assert retried.status_code == 201, retried.text
        assert retried.json()["idempotent_replay"] is False


# --------------------------------------------------------------------------- #
# Logs
# --------------------------------------------------------------------------- #


def _uncache_app_loggers() -> None:
    """Make the app's module-level loggers re-read structlog's configuration.

    `configure_logging` sets `cache_logger_on_first_use`, and structlog
    implements that by overwriting `BoundLoggerLazyProxy.bind` with a closure
    over an already-assembled logger — processors included. So a module whose
    logger has fired once ignores every later `structlog.configure`. Dropping
    the cached `bind` puts the proxy back to lazy.

    Only `app.*` modules are touched, and only for the duration of one test.
    """
    from structlog._config import BoundLoggerLazyProxy

    for name, module in list(sys.modules.items()):
        if not name.startswith("app.") or module is None:
            continue
        for value in list(vars(module).values()):
            if isinstance(value, BoundLoggerLazyProxy):
                value.__dict__.pop("bind", None)


@contextlib.contextmanager
def recording_logs():  # type: ignore[no-untyped-def]
    """Record every event dict the app emits, *before* redaction.

    The two obvious tools both capture nothing here, which is the dangerous
    way for a log assertion to fail — it passes:

    * `structlog.testing.capture_logs` replaces the processor chain, but
      already-cached loggers never look at it again.
    * `capsys`/`capfd` miss it because `PrintLoggerFactory` took `sys.stdout`
      at configure time and bound `.write` directly.

    So: prepend a recorder to the real chain and un-cache the app's loggers so
    they pick it up. The recorder runs first, ahead of redaction, which makes
    this the strong assertion — the handlers never hand private content to a
    logger at all, rather than handing it over and being saved by redaction.
    Redaction stays the net underneath, not the thing under test.

    Enter this *after* the app's lifespan has configured logging.
    """
    import structlog

    original = list(structlog.get_config()["processors"])
    recorded: list[dict] = []

    def recorder(_logger, method_name, event_dict):  # type: ignore[no-untyped-def]
        recorded.append({"_level": method_name, **event_dict})
        return event_dict

    structlog.configure(processors=[recorder, *original])
    _uncache_app_loggers()
    try:
        yield recorded
    finally:
        structlog.configure(processors=original)
        _uncache_app_loggers()


class TestNothingPrivateReachesALog:
    """Run against the most verbose configuration AUra ships.

    The shared `test_settings` log at WARNING, where
    `make_filtering_bound_logger` discards an `info()` call before any
    processor sees it — a leak test under that level would pass by observing
    nothing. These build their own client at DEBUG, which is both the honest
    way to make the assertion non-vacuous and the right threat model: an
    operator turning logging all the way up must not thereby start recording
    what customers asked their bank.
    """

    @pytest.fixture
    def verbose_settings(self, test_settings):  # type: ignore[no-untyped-def]
        return test_settings.model_copy(update={"log_level": "DEBUG"})

    async def test_a_whole_submission_logs_no_content_and_no_token(  # type: ignore[no-untyped-def]
        self, app_client_factory, verbose_settings, auth_headers
    ) -> None:
        token = auth_headers(ALICE)["Authorization"].removeprefix("Bearer ")
        headers = {"Authorization": f"Bearer {token}"}
        question = "What are the savings account charges for a zero balance account?"
        title = "Charges I asked about in private"

        async with app_client_factory(settings=verbose_settings) as client:
            with recording_logs() as events:
                created = await _open(client, headers, title=title)
                posted = await client.post(
                    f"{CONVERSATIONS}/{created['id']}/messages",
                    json={"question": question},
                    headers=headers,
                )
                assert posted.status_code == 201, posted.text
                await client.get(f"{CONVERSATIONS}/{created['id']}", headers=headers)
                await client.patch(
                    f"{CONVERSATIONS}/{created['id']}",
                    json={"title": "Renamed in private"},
                    headers=headers,
                )

        names = [event.get("event") for event in events]
        assert (
            "conversation_message_stored" in names
        ), f"the submission logged nothing, so this assertion is vacuous; saw {names}"
        emitted = repr(events)
        answer = posted.json()["assistant_message"]["content"]
        for secret in (question, title, "Renamed in private", token, ALICE):
            assert secret not in emitted, f"{secret[:24]!r}... was passed to a logger"
        assert answer not in emitted, "the assistant's answer was passed to a logger"

    async def test_a_rejected_token_is_not_logged(  # type: ignore[no-untyped-def]
        self, app_client_factory, verbose_settings, auth_headers
    ) -> None:
        """A failed authentication is exactly when a token is most likely to
        be logged "for debugging", and exactly when it must not be."""
        token = auth_headers(ALICE, expires_in=-60)["Authorization"].removeprefix("Bearer ")

        async with app_client_factory(settings=verbose_settings) as client:
            with recording_logs() as events:
                response = await client.get(
                    CONVERSATIONS, headers={"Authorization": f"Bearer {token}"}
                )

        assert response.status_code == 401
        assert events, "the rejection logged nothing, so this assertion is vacuous"
        assert token not in repr(events)
        assert token not in response.text


# --------------------------------------------------------------------------- #
# Production configuration
# --------------------------------------------------------------------------- #


PROD = {
    "database_url": "postgresql+asyncpg://u:p@localhost:5432/d",
    "env": "production",
    "clerk_issuer": "https://example.clerk.accounts.dev",
    "embedding_provider": "bge_m3",
    "cors_origins": ["https://app.example.com"],
    "job_queue": "celery",
    "answer_provider": "extractive",
}


class TestProductionStartup:
    def test_the_test_auth_override_is_refused(self) -> None:
        """Conversations make the override materially worse: it would let
        anyone mint an identity and then read that identity's history."""
        with pytest.raises(ValidationError) as caught:
            Settings(  # type: ignore[arg-type]
                **PROD,
                auth_test_override_enabled=True,
                auth_test_override_secret="not-empty",
            )

        assert "auth_test_override_enabled" in str(caught.value)

    def test_production_still_requires_an_issuer(self) -> None:
        """Without an issuer there is nothing to verify a token against, and
        every conversation would belong to whoever asked for it."""
        without_issuer = {**PROD, "clerk_issuer": ""}

        with pytest.raises(ValidationError):
            Settings(**without_issuer)  # type: ignore[arg-type]
