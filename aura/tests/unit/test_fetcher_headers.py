"""Configured request headers, and what configuration may not do.

The setting exists so that a header or token a site owner issues for an
authorised sandbox can be supplied without a code change. The tests that
matter here are the ones about its limits: a configuration knob that could set
`User-Agent` or `Cookie` would be a knob for impersonating a browser, and the
honest user agent is a standing commitment, not a default.

The secret-leak test is the other half. The whole point of the setting is that
the values may be credentials, so a log line that echoed one would turn a
feature into an incident.
"""

from __future__ import annotations

import json

import pytest
import structlog

from app.core.config import Settings
from app.services.ingestion.web.fetcher import WebFetcher, parse_extra_headers


@pytest.fixture
def captured_logs():
    """Everything structlog emits during the test, as dicts."""
    entries: list[dict] = []

    def sink(_logger, _name, event_dict):
        entries.append(dict(event_dict))
        raise structlog.DropEvent

    original = structlog.get_config()["processors"]
    structlog.configure(processors=[sink])
    try:
        yield entries
    finally:
        structlog.configure(processors=original)


class TestParsing:
    def test_an_issued_token_is_passed_through(self):
        headers = parse_extra_headers('{"X-AU-Sandbox-Token": "issued-value"}')
        assert headers == {"X-AU-Sandbox-Token": "issued-value"}

    @pytest.mark.parametrize("raw", [None, "", "   "])
    def test_absent_configuration_is_not_an_error(self, raw):
        assert parse_extra_headers(raw) == {}

    @pytest.mark.parametrize("raw", ["not json", "[1, 2]", '"a string"', "null"])
    def test_malformed_configuration_costs_the_header_not_the_crawl(self, raw):
        """A typo in an operator's environment must not take the run down."""
        assert parse_extra_headers(raw) == {}

    @pytest.mark.parametrize("header", ["User-Agent", "user-agent", "Cookie", "COOKIE"])
    def test_the_identity_headers_cannot_be_set(self, header):
        """AUra identifies itself honestly and carries no session state.

        Both of those are commitments made to the site owner, so neither can
        be undone by an environment variable — including by case.
        """
        assert parse_extra_headers(json.dumps({header: "anything"})) == {}

    def test_a_newline_in_a_value_is_refused(self):
        """A newline in a header value is request splitting, not a header."""
        assert parse_extra_headers('{"X-Trace": "a\\r\\nX-Injected: 1"}') == {}

    def test_a_non_string_entry_is_dropped_without_dropping_the_rest(self):
        headers = parse_extra_headers('{"X-Good": "yes", "X-Bad": 5}')
        assert headers == {"X-Good": "yes"}


class TestNoSecretsInLogs:
    def test_the_value_is_never_logged(self, captured_logs):
        """Only key names reach the log; values are the reason this is a secret."""
        parse_extra_headers('{"X-AU-Sandbox-Token": "sk-live-do-not-log-me"}')
        rendered = json.dumps(captured_logs)
        assert "sk-live-do-not-log-me" not in rendered
        assert "X-AU-Sandbox-Token" in rendered

    def test_a_rejected_header_does_not_leak_its_value_either(self, captured_logs):
        parse_extra_headers('{"Cookie": "session=super-secret"}')
        rendered = json.dumps(captured_logs)
        assert "super-secret" not in rendered
        assert "session" not in rendered


class TestClientConstruction:
    def _client(self, **overrides):
        settings = Settings(**overrides)
        fetcher = WebFetcher(settings)
        return fetcher._build_client()

    def test_http2_is_offered(self):
        """Negotiated over ALPN; a server without h2 still gets HTTP/1.1."""
        client = self._client()
        assert client._transport._pool._http2 is True

    def test_the_honest_user_agent_and_truthful_negotiation_headers_are_sent(self):
        client = self._client()
        assert client.headers["user-agent"].startswith("AUraBot/")
        assert client.headers["accept-language"].startswith("en-IN")
        assert "text/html" in client.headers["accept"]

    def test_a_configured_header_reaches_the_client(self):
        client = self._client(crawl_extra_headers_json='{"X-AU-Sandbox-Token": "issued"}')
        assert client.headers["x-au-sandbox-token"] == "issued"

    def test_configuration_cannot_replace_the_user_agent(self):
        """The end-to-end version of the parsing rule, through real settings."""
        client = self._client(crawl_extra_headers_json='{"User-Agent": "Mozilla/5.0 (Windows NT)"}')
        assert client.headers["user-agent"].startswith("AUraBot/")

    def test_redirects_are_still_followed_by_hand(self):
        """Guarding the invariant the rest of the fetcher's checks depend on."""
        assert self._client().follow_redirects is False
