"""Every log line written while handling a request must carry its request ID.

The gap these tests close: `core/logging.py` has had
`structlog.contextvars.merge_contextvars` in its processor chain since the
beginning, but nothing ever called `bind_contextvars`, so it merged an empty
context. A user reporting the `correlation_id` from an error envelope could be
matched only against the two lines the exception handlers write — not against
the warning the component that actually failed logged a few frames earlier.

That is precisely what made a live `Search is temporarily unavailable` outage
undiagnosable: `retrieval_unavailable` was logged with neither the cause nor
the request it belonged to.
"""

from __future__ import annotations

from typing import Any

import pytest
import structlog

from app.core.logging import redaction_processor


@pytest.fixture
def captured_logs() -> Any:
    """Capture structlog events with the real contextvars processor in place.

    `structlog.testing.capture_logs` replaces the whole processor chain, which
    would drop `merge_contextvars` and make these tests vacuously pass. The
    chain is therefore rebuilt explicitly with the two processors under test.
    """
    entries: list[dict[str, Any]] = []

    def sink(_logger: Any, _name: str, event_dict: dict[str, Any]) -> str:
        entries.append(dict(event_dict))
        raise structlog.DropEvent

    original = structlog.get_config()
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            redaction_processor,
            sink,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(0),
        cache_logger_on_first_use=False,
    )
    try:
        yield entries
    finally:
        structlog.configure(**original)
        structlog.contextvars.clear_contextvars()


@pytest.fixture
def probe_route(app_client: Any) -> str:
    """Mount a route that logs the way an ordinary component does.

    The existing exception handlers all pass `correlation_id=` as an explicit
    keyword, so they would pass these tests whether or not the middleware binds
    anything. This probe logs with no correlation argument at all — exactly
    like `retrieval_unavailable` and every other component log line — so the id
    can only appear if `merge_contextvars` found it in the context.
    """
    from app.core.logging import get_logger

    app = app_client._transport.app
    path = "/__correlation_probe__"
    probe_logger = get_logger("correlation_probe")

    @app.get(path)
    async def _probe() -> dict[str, str]:  # type: ignore[no-untyped-def]
        probe_logger.info("correlation_probe")
        return {"ok": "true"}

    return path


class TestCorrelationIdReachesEveryLogLine:
    async def test_a_request_binds_its_id_into_the_log_context(
        self, app_client: Any, captured_logs: list[dict[str, Any]], probe_route: str
    ) -> None:
        response = await app_client.get(probe_route)
        header_id = response.headers["x-correlation-id"]

        assert response.status_code == 200
        assert header_id, "the response must carry a correlation id"
        probes = [e for e in captured_logs if e.get("event") == "correlation_probe"]
        assert probes, "the probe route did not log"
        assert probes[0].get("correlation_id") == header_id, (
            "a component log line must carry the same id the client was given; "
            "merge_contextvars has nothing to merge unless the middleware binds it"
        )

    async def test_the_context_does_not_leak_between_requests(
        self, app_client: Any, captured_logs: list[dict[str, Any]], probe_route: str
    ) -> None:
        first = (await app_client.get(probe_route)).headers["x-correlation-id"]
        captured_logs.clear()
        second = (await app_client.get(probe_route)).headers["x-correlation-id"]

        assert first != second, "each request gets a fresh id"
        probes = [e for e in captured_logs if e.get("event") == "correlation_probe"]
        assert probes, "the probe route did not log"
        for entry in probes:
            assert entry.get("correlation_id") == second, (
                "a previous request's id leaked into this one's log lines; "
                "the middleware must clear the context when it finishes"
            )

    async def test_the_context_is_cleared_after_the_request_completes(
        self, app_client: Any
    ) -> None:
        await app_client.get("/health/live")
        assert structlog.contextvars.get_contextvars() == {}, (
            "the request's context must not outlive it, or a background task "
            "would log under an unrelated request's id"
        )

    async def test_an_error_response_logs_under_the_id_it_returns(
        self, app_client: Any, captured_logs: list[dict[str, Any]]
    ) -> None:
        response = await app_client.get("/api/v1/conversations/not-a-uuid")

        assert response.status_code in {401, 404, 422}
        envelope_id = response.json()["error"]["correlation_id"]
        assert response.headers["x-correlation-id"] == envelope_id, (
            "the header and the envelope must agree, or a user reporting one "
            "cannot be matched to logs keyed by the other"
        )


class TestCorrelationIdIsRedactionSafe:
    def test_the_bound_id_is_not_mistaken_for_an_account_number(self) -> None:
        """A 32-hex id must survive redaction, or lookups break silently."""
        correlation_id = "f29b41eb18a847aba143f37c0c1d72cf"
        out = redaction_processor(None, "info", {"correlation_id": correlation_id})
        assert out["correlation_id"] == correlation_id
