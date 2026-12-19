"""`Host` header validation.

The deployment context that makes this the control rather than a second one:
`deploy/nginx.conf.template` serves `server_name _` and forwards the client's
value with `proxy_set_header Host $host`, so nothing in front of the
application decides which hostnames it answers for.

Two failure modes are kept distinct throughout, because they fail for
different reasons and an operator reading a log needs to tell them apart:
a **malformed** value is not a hostname at all; an **unexpected** one is a
perfectly good hostname this deployment does not serve.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from app.core.config import LOOPBACK_HOSTS, Environment, Settings
from app.core.hosts import HostValidationMiddleware, normalise_host


class TestNormalisation:
    """What counts as a hostname, and what one spelling of it is."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("aura.example.com", "aura.example.com"),
            ("aura.example.com:8000", "aura.example.com"),
            # DNS is case-insensitive; an allowlist that missed this would be
            # bypassable by shouting.
            ("AURA.Example.COM", "aura.example.com"),
            # The DNS root dot names the same host.
            ("aura.example.com.", "aura.example.com"),
            ("  aura.example.com  ", "aura.example.com"),
            ("localhost", "localhost"),
            ("localhost:8000", "localhost"),
            ("127.0.0.1", "127.0.0.1"),
            ("127.0.0.1:8000", "127.0.0.1"),
            ("api_internal.svc", "api_internal.svc"),
        ],
    )
    def test_a_valid_host_normalises(self, raw: str, expected: str) -> None:
        assert normalise_host(raw) == expected

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("[::1]", "::1"),
            ("[::1]:8000", "::1"),
            # Starlette's TrustedHostMiddleware yields "[" for these, which is
            # why this module does its own parsing: Vite binds [::1] here.
            ("[0:0:0:0:0:0:0:1]:5173", "::1"),
            ("[2001:db8::1]:443", "2001:db8::1"),
        ],
    )
    def test_bracketed_ipv6_keeps_its_address(self, raw: str, expected: str) -> None:
        assert normalise_host(raw) == expected

    @pytest.mark.parametrize(
        ("raw", "why"),
        [
            ("", "empty"),
            ("   ", "whitespace only"),
            ("exam ple.com", "internal space"),
            ("example.com\r\nX-Evil: 1", "header splitting"),
            ("example.com\x00", "null byte"),
            ("example.com\tmore", "tab"),
            ("http://example.com", "scheme"),
            ("example.com/path", "path"),
            ("user@example.com", "userinfo"),
            ("example.com:", "empty port"),
            ("example.com:abc", "non-numeric port"),
            ("example.com:0", "port zero"),
            ("example.com:99999", "port out of range"),
            ("::1", "unbracketed ipv6"),
            ("[::1", "unclosed bracket"),
            ("[not-an-address]", "bad ipv6 literal"),
            ("[::1]junk", "trailing junk after bracket"),
            ("-example.com", "label starts with a hyphen"),
            ("example-.com", "label ends with a hyphen"),
            ("exam|ple.com", "pipe"),
            (".", "bare root"),
            ("a" * 300, "over the length ceiling"),
        ],
    )
    def test_a_malformed_value_is_refused(self, raw: str, why: str) -> None:
        assert normalise_host(raw) is None, why


class TestConfiguration:
    def test_a_bare_hostname_is_accepted(self) -> None:
        settings = Settings(allowed_hosts=["aura.example.com", "api.example.com"])
        assert settings.allowed_hosts == ["aura.example.com", "api.example.com"]

    def test_the_comma_separated_environment_form_parses(self) -> None:
        settings = Settings(allowed_hosts="aura.example.com, api.example.com")
        assert settings.allowed_hosts == ["aura.example.com", "api.example.com"]

    def test_entries_are_stored_normalised(self) -> None:
        # So that a config entry and a request header are compared in one
        # spelling rather than as raw strings.
        assert Settings(allowed_hosts=["AURA.Example.COM."]).allowed_hosts == [
            "aura.example.com"
        ]

    @pytest.mark.parametrize("wildcard", ["*", "*.example.com", "all", "true"])
    def test_a_wildcard_is_refused_rather_than_narrowed(self, wildcard: str) -> None:
        with pytest.raises(ValidationError, match="wildcard"):
            Settings(allowed_hosts=[wildcard])

    @pytest.mark.parametrize(
        "entry",
        ["https://aura.example.com", "aura.example.com/", "aura.example.com/api"],
    )
    def test_a_scheme_or_path_is_refused(self, entry: str) -> None:
        # Silently keeping one would be a rule that can never match, which
        # reads as coverage while providing none.
        with pytest.raises(ValidationError, match="bare hostname"):
            Settings(allowed_hosts=[entry])

    def test_a_port_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="without a port"):
            Settings(allowed_hosts=["aura.example.com:8000"])

    @pytest.mark.parametrize(
        ("entry", "expected"),
        [
            ("::1", "::1"),
            ("[::1]", "::1"),
            ("2001:db8::1", "2001:db8::1"),
            ("10.0.0.4", "10.0.0.4"),
        ],
    )
    def test_an_ip_literal_can_be_allowlisted(self, entry: str, expected: str) -> None:
        # Unbracketed here on purpose: a config entry is a name, not an
        # authority, so there is no port for it to be ambiguous with.
        assert Settings(allowed_hosts=[entry]).allowed_hosts == [expected]

    def test_a_malformed_entry_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="not a valid hostname"):
            Settings(allowed_hosts=["exam ple.com"])


class TestEffectiveList:
    def test_loopback_is_always_present(self) -> None:
        # The production image's own HEALTHCHECK curls 127.0.0.1.
        effective = Settings(allowed_hosts=["aura.example.com"]).effective_allowed_hosts
        for host in LOOPBACK_HOSTS:
            assert host in effective

    def test_local_development_needs_no_configuration(self) -> None:
        # The Vite proxy targets localhost:8000; dev_up.sh polls 127.0.0.1.
        effective = Settings(env=Environment.development).effective_allowed_hosts
        assert "localhost" in effective
        assert "127.0.0.1" in effective
        assert "::1" in effective

    def test_configured_hosts_are_added_not_substituted(self) -> None:
        effective = Settings(allowed_hosts=["aura.example.com"]).effective_allowed_hosts
        assert "aura.example.com" in effective
        assert "localhost" in effective

    def test_the_test_client_host_is_withheld_from_production(self) -> None:
        assert "testserver" in Settings(env=Environment.test).effective_allowed_hosts
        production = _production_settings(allowed_hosts=["aura.example.com"])
        assert "testserver" not in production.effective_allowed_hosts


class TestProductionConfiguration:
    def test_production_refuses_to_start_without_an_allowlist(self) -> None:
        with pytest.raises(ValidationError, match="allowed_hosts is required in production"):
            _production_settings()

    def test_production_starts_with_one(self) -> None:
        settings = _production_settings(allowed_hosts=["aura.example.com"])
        assert settings.allowed_hosts == ["aura.example.com"]

    def test_production_cannot_be_opened_up_with_a_wildcard(self) -> None:
        # The field validator runs first, so there is no spelling of "*" that
        # satisfies the production requirement above.
        with pytest.raises(ValidationError, match="wildcard"):
            _production_settings(allowed_hosts=["*"])


def _guarded_app(*allowed: str) -> FastAPI:
    app = FastAPI()
    app.add_middleware(HostValidationMiddleware, allowed_hosts=allowed)

    @app.get("/ping")
    async def ping() -> dict[str, bool]:
        return {"ok": True}

    return app


async def _request(app: FastAPI, *host_values: str) -> tuple[int, Any]:
    """Call the ASGI app with exactly these `Host` headers.

    Driven at the ASGI layer rather than through httpx on purpose: an HTTP
    client refuses to *send* a header containing a newline or to send the
    header twice, which is precisely the input this middleware exists to
    refuse. Testing through a client would only prove the client validates.
    """
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/ping",
        "raw_path": b"/ping",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", value.encode("utf-8", "surrogateescape")) for value in host_values],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)

    start = next(message for message in sent if message["type"] == "http.response.start")
    body = b"".join(
        message.get("body", b"") for message in sent if message["type"] == "http.response.body"
    )
    return start["status"], json.loads(body) if body else None


class TestAllowedHostsReachTheApplication:
    async def test_a_configured_host_is_served(self) -> None:
        status, body = await _request(_guarded_app("aura.example.com"), "aura.example.com")
        assert status == 200
        assert body == {"ok": True}

    async def test_the_port_does_not_have_to_match(self) -> None:
        # The socket already decided the port; the header adds nothing.
        status, _ = await _request(_guarded_app("aura.example.com"), "aura.example.com:8443")
        assert status == 200

    async def test_case_does_not_have_to_match(self) -> None:
        status, _ = await _request(_guarded_app("aura.example.com"), "AURA.EXAMPLE.COM")
        assert status == 200

    async def test_the_vite_proxy_flow_is_served(self) -> None:
        # vite.config.ts targets http://localhost:8000 by default, so this is
        # the exact header local development sends.
        status, _ = await _request(_guarded_app(*LOOPBACK_HOSTS), "localhost:8000")
        assert status == 200

    async def test_the_container_healthcheck_flow_is_served(self) -> None:
        # deploy/Dockerfile: curl -fsS http://127.0.0.1:8000/health/ready
        status, _ = await _request(_guarded_app(*LOOPBACK_HOSTS), "127.0.0.1:8000")
        assert status == 200

    async def test_the_ipv6_loopback_flow_is_served(self) -> None:
        # Vite binds [::1] on this platform. Starlette's own middleware
        # refuses this one no matter how the allowlist is written.
        status, _ = await _request(_guarded_app(*LOOPBACK_HOSTS), "[::1]:8000")
        assert status == 200


class TestRejectedHosts:
    @pytest.mark.parametrize(
        "host",
        [
            "evil.example.com",
            "attacker.test",
            # A suffix of an allowed host is still a different host.
            "notaura.example.com",
            "aura.example.com.evil.test",
            # A prefix of one, likewise.
            "aura.example",
        ],
    )
    async def test_an_unexpected_host_is_refused(self, host: str) -> None:
        status, body = await _request(_guarded_app("aura.example.com"), host)
        assert status == 400
        assert body["error"]["code"] == "invalid_host"

    @pytest.mark.parametrize(
        "host",
        [
            "exam ple.com",
            "aura.example.com\r\nX-Evil: 1",
            "http://aura.example.com",
            "aura.example.com/admin",
            "aura.example.com:notaport",
            "[::1",
        ],
    )
    async def test_a_malformed_host_is_refused(self, host: str) -> None:
        status, body = await _request(_guarded_app("aura.example.com"), host)
        assert status == 400
        assert body["error"]["code"] == "invalid_host"

    async def test_a_missing_host_is_refused(self) -> None:
        status, body = await _request(_guarded_app("aura.example.com"))
        assert status == 400
        assert body["error"]["code"] == "invalid_host"

    async def test_duplicate_host_headers_are_refused(self) -> None:
        # No single correct interpretation, and disagreeing ones between a
        # cache, a proxy and the application are what smuggling exploits.
        status, body = await _request(
            _guarded_app("aura.example.com"), "aura.example.com", "evil.example.com"
        )
        assert status == 400
        assert body["error"]["code"] == "invalid_host"

    async def test_the_refusal_does_not_enumerate_the_allowlist(self) -> None:
        status, body = await _request(_guarded_app("aura.example.com", "internal.vpc"), "evil.test")
        assert status == 400
        serialised = json.dumps(body)
        assert "aura.example.com" not in serialised
        assert "internal.vpc" not in serialised

    async def test_the_refusal_uses_the_standard_error_envelope(self) -> None:
        # Every other error from this API has this shape; a client that parses
        # errors should not need a special case for this one.
        _, body = await _request(_guarded_app("aura.example.com"), "evil.test")
        assert set(body) == {"error"}
        assert {"code", "message", "correlation_id"} <= set(body["error"])
        assert body["error"]["correlation_id"]


class TestApplicationWiring:
    def test_the_real_application_installs_the_middleware(self) -> None:
        from app.main import create_app

        app = create_app(Settings(env=Environment.test, allowed_hosts=["aura.example.com"]))
        installed = [middleware.cls for middleware in app.user_middleware]
        assert HostValidationMiddleware in installed

    def test_it_is_outermost(self) -> None:
        # So a request for a hostname this deployment does not serve is
        # refused before authentication, rate limiting or body buffering.
        from app.main import create_app

        app = create_app(Settings(env=Environment.test, allowed_hosts=["aura.example.com"]))
        assert app.user_middleware[0].cls is HostValidationMiddleware


def _production_settings(**overrides: object) -> Settings:
    """Production settings that are valid apart from what a test is probing."""
    base: dict[str, object] = {
        "env": Environment.production,
        "clerk_issuer": "https://clerk.example.com",
        "clerk_jwks_url": "https://clerk.example.com/.well-known/jwks.json",
        "cors_origins": ["https://aura.example.com"],
        "embedding_provider": "bge_m3",
        "asr_provider": "disabled",
        "job_queue": "celery",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]
