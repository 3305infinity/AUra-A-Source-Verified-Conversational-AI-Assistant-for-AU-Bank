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

from app.core.config import Settings
from app.services.ingestion.web import fetcher as fetcher_module
from app.services.ingestion.web.fetcher import WebFetcher, parse_extra_headers


class _RecordingLogger:
    """A stand-in for the module logger that keeps what it was told.

    Swapping the module's logger rather than reconfiguring structlog is
    deliberate. `configure_logging()` sets `cache_logger_on_first_use=True`
    and this module binds its logger at import, so a later
    `structlog.configure(...)` does not reach it: whichever test ran first
    decides the processor chain. This fixture used to do exactly that, and in
    a full-suite run it captured nothing at all -- which left
    `assert "sk-live-do-not-log-me" not in rendered` passing against an empty
    list. A leak test that cannot see the log does not test anything, so the
    capture here does not depend on global state.
    """

    def __init__(self) -> None:
        self.entries: list[dict] = []

    def _record(self, level: str, event: str, **kwargs: object) -> None:
        self.entries.append({"level": level, "event": event, **kwargs})

    def debug(self, event: str, **kwargs: object) -> None:
        self._record("debug", event, **kwargs)

    def info(self, event: str, **kwargs: object) -> None:
        self._record("info", event, **kwargs)

    def warning(self, event: str, **kwargs: object) -> None:
        self._record("warning", event, **kwargs)

    def error(self, event: str, **kwargs: object) -> None:
        self._record("error", event, **kwargs)


@pytest.fixture
def captured_logs(monkeypatch):
    """Everything the fetcher module logs during the test, as dicts."""
    recorder = _RecordingLogger()
    monkeypatch.setattr(fetcher_module, "logger", recorder)
    return recorder.entries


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
        # Proof that the capture works, so the absence below means absence
        # from a log that was written, not absence of a log.
        assert captured_logs, "nothing was captured; the leak assertion would be vacuous"
        assert "X-AU-Sandbox-Token" in rendered
        assert "sk-live-do-not-log-me" not in rendered

    def test_a_rejected_header_does_not_leak_its_value_either(self, captured_logs):
        parse_extra_headers('{"Cookie": "session=super-secret"}')
        rendered = json.dumps(captured_logs)
        assert captured_logs, "nothing was captured; the leak assertion would be vacuous"
        assert "crawl.extra_headers.rejected" in rendered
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
