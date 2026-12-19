"""Contract tests for the versioned public API.

These exist to make an accidental breaking change loud. They are not a second
copy of the feature tests: they assert the properties an external integrator
depends on and cannot see from inside the repository.

What is pinned here
-------------------
1. **The route inventory.** Every operation is listed with the audience it is
   built for. Adding, removing, renaming or re-pathing an operation fails this
   file until the inventory is updated deliberately, which is the moment to
   ask whether the change is backward compatible.
2. **The public/internal split.** Nothing an unauthenticated browser can reach
   may appear outside the widget boundary and the health probes. Enforced by
   issuing the real requests, not by reading decorators.
3. **The error envelope.** One shape, for every failure, including the ones
   the framework raises.
4. **Response field names** for the endpoints a customer integration reads.
   Fields may be added; removing or renaming one breaks a client silently,
   which is exactly what a version bump is for.
5. **The committed OpenAPI document** matches the implementation.

What is deliberately not pinned
-------------------------------
Response *values*, ordering, and anything the corpus affects. A contract test
that asserts an answer's text would fail on every re-crawl and teach people to
ignore this file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.main import create_app

_ROOT = Path(__file__).resolve().parents[2]

WIDGET_SECRET = "contract-test-widget-secret-not-real-0123456789"

# --------------------------------------------------------------------------- #
# The inventory
# --------------------------------------------------------------------------- #

#: Reachable by an anonymous browser on a customer's website. Authenticated by
#: a widget session token minted at the boundary, or by nothing at all.
PUBLIC_WIDGET = {
    ("GET", "/api/v1/widget/{widget_id}/config"),
    ("POST", "/api/v1/widget/{widget_id}/session"),
    ("POST", "/api/v1/widget/{widget_id}/conversations"),
    ("POST", "/api/v1/widget/{widget_id}/conversations/{conversation_id}/messages"),
    ("PUT", "/api/v1/widget/{widget_id}/messages/{message_id}/feedback"),
}

#: Unauthenticated on purpose, and carrying nothing but liveness.
PUBLIC_UNAUTHENTICATED = {
    ("GET", "/health/live"),
    ("GET", "/health/ready"),
    ("GET", "/api/v1/health/live"),
    ("GET", "/api/v1/health/ready"),
}

#: Requires a verified Clerk identity. Everything is scoped to that tenant.
FIRST_PARTY = {
    ("GET", "/api/v1/analytics/answers"),
    ("POST", "/api/v1/answers"),
    ("POST", "/api/v1/assistant/query"),
    ("GET", "/api/v1/conversations"),
    ("POST", "/api/v1/conversations"),
    ("GET", "/api/v1/conversations/{conversation_id}"),
    ("PATCH", "/api/v1/conversations/{conversation_id}"),
    ("DELETE", "/api/v1/conversations/{conversation_id}"),
    ("POST", "/api/v1/conversations/{conversation_id}/messages"),
    # Corpus readiness and verified starter questions. First-party: it reports
    # one tenant's indexed content, so it is scoped by the caller's token.
    ("GET", "/api/v1/corpus/status"),
    ("GET", "/api/v1/documents"),
    ("POST", "/api/v1/documents"),
    ("GET", "/api/v1/documents/{document_id}"),
    ("DELETE", "/api/v1/documents/{document_id}"),
    ("GET", "/api/v1/documents/{document_id}/status"),
    ("POST", "/api/v1/documents/{document_id}/retry"),
    ("GET", "/api/v1/feedback/summary"),
    ("GET", "/api/v1/messages/{message_id}/feedback"),
    ("PUT", "/api/v1/messages/{message_id}/feedback"),
    ("DELETE", "/api/v1/messages/{message_id}/feedback"),
    ("POST", "/api/v1/retrieval/search"),
    ("GET", "/api/v1/sources"),
    ("POST", "/api/v1/sources"),
    ("GET", "/api/v1/sources/{source_id}"),
    ("POST", "/api/v1/sources/{source_id}/crawl"),
    ("GET", "/api/v1/sources/{source_id}/jobs"),
    ("GET", "/api/v1/sources/{source_id}/versions"),
    ("GET", "/api/v1/voice/capability"),
    ("POST", "/api/v1/voice/transcribe"),
    ("GET", "/api/v1/widgets"),
    ("POST", "/api/v1/widgets"),
    ("GET", "/api/v1/widgets/{widget_id}"),
    ("PATCH", "/api/v1/widgets/{widget_id}"),
    ("DELETE", "/api/v1/widgets/{widget_id}"),
}

#: Operator surface. Authenticated like the first party, and additionally
#: gated on the operator allowlist. Never exposed to a widget.
ADMIN = {
    ("GET", "/api/v1/admin/analytics/answers"),
    ("GET", "/api/v1/admin/feedback/summary"),
    ("GET", "/api/v1/admin/sources"),
    ("POST", "/api/v1/admin/sources/{source_id}/approval"),
    ("POST", "/api/v1/admin/sources/{source_id}/import"),
    ("GET", "/api/v1/admin/crawl/overview"),
    ("GET", "/api/v1/admin/crawl/inventory"),
    ("GET", "/api/v1/admin/crawl/inventory/{url_id}"),
    ("GET", "/api/v1/admin/crawl/changes"),
    ("GET", "/api/v1/admin/crawl/runs"),
    ("GET", "/api/v1/admin/crawl/runs/{run_id}"),
    ("POST", "/api/v1/admin/crawl/refresh"),
    ("POST", "/api/v1/admin/crawl/retry"),
}

#: Documentation surfaces. Present in development, absent in production.
DEVELOPMENT_ONLY = {
    ("GET", "/openapi.json"),
    ("GET", "/docs"),
    ("GET", "/docs/oauth2-redirect"),
    ("GET", "/redoc"),
}

INVENTORY = PUBLIC_WIDGET | PUBLIC_UNAUTHENTICATED | FIRST_PARTY | ADMIN | DEVELOPMENT_ONLY


def _operations(app: Any) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for route in app.routes:
        methods = getattr(route, "methods", None)
        if not methods:
            continue
        for method in methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            found.add((method, route.path))
    return found


@pytest.fixture(scope="module")
def widget_app():  # type: ignore[no-untyped-def]
    """The application as an integrator sees it: widget boundary mounted."""
    return create_app(settings=Settings(widget_session_secret=WIDGET_SECRET))


# --------------------------------------------------------------------------- #
# 1. The inventory
# --------------------------------------------------------------------------- #


class TestTheRouteInventoryIsPinned:
    def test_no_operation_appeared_without_being_classified(self, widget_app) -> None:  # type: ignore[no-untyped-def]
        """A new endpoint has to be given an audience, on purpose.

        The failure message is the useful part: it names the operation and
        asks the one question that matters -- can a stranger reach it.
        """
        unexpected = _operations(widget_app) - INVENTORY

        assert not unexpected, (
            "New API operations are not in the contract inventory:\n  "
            + "\n  ".join(f"{m} {p}" for m, p in sorted(unexpected))
            + "\n\nAdd each to PUBLIC_WIDGET, PUBLIC_UNAUTHENTICATED, FIRST_PARTY, "
            "ADMIN or DEVELOPMENT_ONLY in this file, after deciding which it is."
        )

    def test_no_operation_disappeared(self, widget_app) -> None:  # type: ignore[no-untyped-def]
        """Removing a path is a breaking change, so it cannot be quiet."""
        missing = INVENTORY - _operations(widget_app)

        assert not missing, (
            "API operations in the contract inventory no longer exist:\n  "
            + "\n  ".join(f"{m} {p}" for m, p in sorted(missing))
            + "\n\nRemoving or re-pathing an endpoint breaks every existing "
            "client. If that is intended, it belongs in /api/v2 with a "
            "deprecation notice on v1 -- see docs/api-versioning.md."
        )

    def test_every_api_operation_is_version_prefixed(self, widget_app) -> None:  # type: ignore[no-untyped-def]
        """Only the unversioned health probes may sit outside /api/v1."""
        unversioned = {
            (method, path)
            for method, path in _operations(widget_app)
            if not path.startswith("/api/v1/")
        }

        assert unversioned <= PUBLIC_UNAUTHENTICATED | DEVELOPMENT_ONLY

    async def test_the_widget_boundary_is_inert_when_unconfigured(  # type: ignore[no-untyped-def]
        self, app_client_factory, test_settings
    ):
        """No secret, no public surface.

        The paths stay mounted -- unmounting them would make their presence a
        signal in itself -- but every one answers 404, the same answer an
        unknown widget id gets. A deployment that has not configured the
        boundary therefore exposes nothing, and cannot be distinguished from
        one that has, which is the point.
        """
        settings = test_settings.model_copy(update={"widget_session_secret": ""})
        assert not settings.widget_enabled

        async with app_client_factory(settings=settings) as client:
            public_id = "A" * 32
            for method, path in sorted(PUBLIC_WIDGET):
                url = (
                    path.replace("{widget_id}", public_id)
                    .replace("{conversation_id}", "00000000-0000-0000-0000-000000000000")
                    .replace("{message_id}", "00000000-0000-0000-0000-000000000000")
                )

                response = await client.request(method, url, json={})

                assert response.status_code == 404, f"{method} {path} -> {response.status_code}"


# --------------------------------------------------------------------------- #
# 2. The public/internal split, by issuing the requests
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("method", "path"),
    sorted(FIRST_PARTY | ADMIN),
    ids=lambda value: value if isinstance(value, str) else str(value),
)
async def test_no_authenticated_route_answers_without_a_token(  # type: ignore[no-untyped-def]
    app_client, method, path
):
    """Every first-party and admin operation refuses an anonymous caller.

    Issued as a real request with placeholder path parameters. The assertion
    is deliberately about what is *not* returned: anything in the 2xx range,
    or a 422, would mean the handler ran before the identity was checked.
    """
    url = (
        path.replace("{conversation_id}", "00000000-0000-0000-0000-000000000000")
        .replace("{document_id}", "00000000-0000-0000-0000-000000000000")
        .replace("{message_id}", "00000000-0000-0000-0000-000000000000")
        .replace("{source_id}", "00000000-0000-0000-0000-000000000000")
        .replace("{run_id}", "00000000-0000-0000-0000-000000000000")
        .replace("{url_id}", "00000000-0000-0000-0000-000000000000")
        .replace("{widget_id}", "00000000-0000-0000-0000-000000000000")
    )

    response = await app_client.request(method, url, json={})

    assert response.status_code in (401, 403, 503), (
        f"{method} {path} answered an anonymous caller with "
        f"{response.status_code}: {response.text[:200]}"
    )


class TestThePublicSurfaceIsOnlyWhatItShouldBe:
    def test_the_only_anonymous_api_paths_are_the_widget_and_health(self) -> None:
        """Stated as a set so a new anonymous route cannot slip in unnoticed."""
        anonymous = PUBLIC_WIDGET | PUBLIC_UNAUTHENTICATED

        assert not (anonymous & (FIRST_PARTY | ADMIN))
        assert all(
            path.startswith("/api/v1/widget/") or "/health/" in path for _, path in anonymous
        )

    def test_no_admin_path_is_reachable_through_the_widget_prefix(self) -> None:
        """A widget path that contained /admin/ would be a routing mistake."""
        assert not any("admin" in path for _, path in PUBLIC_WIDGET)


# --------------------------------------------------------------------------- #
# 3. The error envelope
# --------------------------------------------------------------------------- #


def _assert_envelope(body: dict[str, Any]) -> None:
    assert set(body) == {"error"}, body
    error = body["error"]
    assert isinstance(error.get("code"), str) and error["code"]
    assert isinstance(error.get("message"), str) and error["message"]
    assert isinstance(error.get("correlation_id"), str) and error["correlation_id"]


class TestTheErrorEnvelopeIsStable:
    async def test_a_missing_route_uses_the_envelope(self, app_client) -> None:  # type: ignore[no-untyped-def]
        """Framework 404s are the ones that usually escape the envelope."""
        response = await app_client.get("/api/v1/does-not-exist")

        assert response.status_code == 404
        _assert_envelope(response.json())

    async def test_a_wrong_method_uses_the_envelope(self, app_client) -> None:  # type: ignore[no-untyped-def]
        response = await app_client.delete("/api/v1/health/live")

        assert response.status_code == 405
        _assert_envelope(response.json())

    async def test_a_validation_failure_uses_the_envelope(  # type: ignore[no-untyped-def]
        self, app_client, auth_headers
    ):
        response = await app_client.post(
            "/api/v1/conversations/00000000-0000-0000-0000-000000000000/messages",
            json={"question": ""},
            headers=auth_headers("contract_user"),
        )

        assert response.status_code == 422
        body = response.json()
        _assert_envelope(body)
        assert body["error"]["code"] == "validation_error"
        # The field list is part of the contract: clients highlight inputs
        # with it. Its shape is pinned, its contents are not.
        for field in body["error"]["details"]["fields"]:
            assert set(field) == {"field", "reason"}

    async def test_an_unauthenticated_call_uses_the_envelope(self, app_client) -> None:  # type: ignore[no-untyped-def]
        response = await app_client.get("/api/v1/conversations")

        assert response.status_code in (401, 503)
        _assert_envelope(response.json())

    async def test_a_correlation_id_is_returned_in_the_header_too(  # type: ignore[no-untyped-def]
        self, app_client
    ):
        """Support asks for this id; it must be visible without a body."""
        response = await app_client.get("/api/v1/does-not-exist")

        assert response.headers["x-correlation-id"] == response.json()["error"]["correlation_id"]


# --------------------------------------------------------------------------- #
# 4. Response field names a client reads
# --------------------------------------------------------------------------- #

#: Fields an integration binds to. Additions are compatible and allowed;
#: a removal or a rename is what this guards.
REQUIRED_RESPONSE_FIELDS: dict[str, set[str]] = {
    "WidgetPublicConfig": {"widget_id", "appearance", "disclaimer", "max_messages"},
    "WidgetSessionRead": {"token", "expires_in", "config"},
    "WidgetAppearance": {
        "theme",
        "accent_colour",
        "position",
        "assistant_name",
        "welcome_message",
        "launcher_label",
        "logo_url",
        "launcher_icon_url",
        "show_header",
        "footer_note",
        "start_open",
        "default_language",
        "available_languages",
        "suggested_questions",
    },
    "ConversationRead": {
        "id",
        "title",
        "created_at",
        "updated_at",
        "archived_at",
        "message_count",
    },
    "ConversationMessageRead": {
        "id",
        "role",
        "content",
        "created_at",
        "intent",
        "status",
        "response",
    },
    "MessageTurnRead": {
        "conversation",
        "user_message",
        "assistant_message",
        "idempotent_replay",
    },
    "FeedbackRead": {
        "id",
        "message_id",
        "conversation_id",
        "rating",
        "reason",
        "comment",
        "answer_status",
        "answer_intent",
        "answer_language",
        "cited_source_version_ids",
        "withdrawn_at",
        "created_at",
    },
}


@pytest.fixture(scope="module")
def schemas(widget_app) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    return widget_app.openapi()["components"]["schemas"]


@pytest.mark.parametrize("name", sorted(REQUIRED_RESPONSE_FIELDS))
def test_a_response_schema_never_loses_a_field(schemas, name) -> None:  # type: ignore[no-untyped-def]
    """Renaming a response field breaks clients silently. This is loud."""
    assert name in schemas, f"{name} is no longer in the published schema"

    present = set(schemas[name].get("properties", {}))
    lost = REQUIRED_RESPONSE_FIELDS[name] - present

    assert not lost, (
        f"{name} no longer publishes {sorted(lost)}.\n"
        "Removing or renaming a response field is a breaking change. "
        "See docs/api-versioning.md."
    )


class TestSafetyFieldsAreNotConfigurable:
    """Platform-enforced behaviour must have no request field at all.

    §3 of the widget requirements forbids configuration that switches off
    citations, grounding or the disclaimer. The strongest form of that is for
    the field not to exist: `extra="forbid"` then turns an attempt into a 422
    rather than a silently ignored key. Pinned here because a later convenience
    field would be easy to add and hard to notice.
    """

    @pytest.mark.parametrize(
        "forbidden",
        ["show_citations", "citations", "grounding", "disclaimer", "safety", "system_prompt"],
    )
    def test_no_appearance_field_can_switch_off_a_safety_control(  # type: ignore[no-untyped-def]
        self, schemas, forbidden
    ):
        assert forbidden not in schemas["WidgetAppearance"].get("properties", {})

    def test_the_appearance_schema_forbids_unknown_fields(self, schemas) -> None:  # type: ignore[no-untyped-def]
        assert schemas["WidgetAppearance"].get("additionalProperties") is False

    def test_the_disclaimer_is_published_as_required(self, schemas) -> None:  # type: ignore[no-untyped-def]
        """A client cannot be handed a config without one."""
        assert "disclaimer" in schemas["WidgetPublicConfig"].get("required", [])


# --------------------------------------------------------------------------- #
# 5. The committed OpenAPI document
# --------------------------------------------------------------------------- #


class TestTheCommittedOpenApiDocumentMatches:
    def test_it_exists(self) -> None:
        assert (_ROOT / "docs" / "openapi" / "v1.json").exists()

    def test_it_is_not_stale(self) -> None:
        """Generated docs must match the real implementation, continuously.

        A specification committed once and never regenerated is worse than no
        specification, because an integrator trusts it.
        """
        from scripts.export_openapi import build_document, serialise

        committed = (_ROOT / "docs" / "openapi" / "v1.json").read_text(encoding="utf-8")

        assert committed == serialise(build_document()), (
            "docs/openapi/v1.json is stale. Regenerate it with\n"
            "  .venv/Scripts/python.exe scripts/export_openapi.py\n"
            "then read the diff before shipping."
        )

    def test_it_documents_the_widget_boundary(self) -> None:
        document = json.loads((_ROOT / "docs" / "openapi" / "v1.json").read_text(encoding="utf-8"))

        for _, path in PUBLIC_WIDGET:
            assert path in document["paths"], f"{path} is missing from the specification"

    def test_it_carries_no_secret(self) -> None:
        """The export enables the widget boundary with a throwaway secret."""
        text = (_ROOT / "docs" / "openapi" / "v1.json").read_text(encoding="utf-8")

        assert "openapi-export-only-not-a-real-secret" not in text
        assert "AURA_WIDGET_SESSION_SECRET" not in text
