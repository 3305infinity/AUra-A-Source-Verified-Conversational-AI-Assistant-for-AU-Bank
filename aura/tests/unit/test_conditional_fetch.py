"""Conditional requests, and telling one HTTP failure from another.

Two defects motivated this file, and both were about collapsing distinctions
the protocol draws for us.

**Every refresh re-downloaded everything.** ETag and Last-Modified were stored
on the version and compared *after* a full download, so a daily refresh of a
corpus that mostly does not change still transferred the whole corpus every
night. `If-None-Match` and `If-Modified-Since` appeared nowhere in the fetcher.

**Every error status was the same error.** Anything >= 400 became one generic
retryable `FetchFailedError`, which is why `refresh.py` could once note that
"403 and connection reset are the same shape of failure". They are not. One is
worth retrying and the other is the site declining — and retrying a 403 is the
first step of the evasion this crawler does not do.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.services.ingestion.web.fetcher import (
    ConditionalValidators,
    FetchBlockedError,
    FetchFailedError,
    FetchGoneError,
    classify_status,
    parse_retry_after,
)


class TestValidatorsBecomeRequestHeaders:
    """What we stored last time has to go back out as a question."""

    def test_an_etag_becomes_if_none_match(self) -> None:
        headers = ConditionalValidators(etag='"v1"').as_headers()
        assert headers == {"If-None-Match": '"v1"'}

    def test_a_last_modified_becomes_if_modified_since(self) -> None:
        stamp = "Wed, 21 Oct 2015 07:28:00 GMT"
        headers = ConditionalValidators(last_modified=stamp).as_headers()
        assert headers == {"If-Modified-Since": stamp}

    def test_both_are_sent_when_both_are_known(self) -> None:
        headers = ConditionalValidators(etag='"v1"', last_modified="X").as_headers()
        assert headers == {"If-None-Match": '"v1"', "If-Modified-Since": "X"}

    def test_nothing_known_means_nothing_sent(self) -> None:
        assert ConditionalValidators().as_headers() == {}

    def test_empty_validators_are_falsey(self) -> None:
        """So a caller can write `validators or None` and get an ordinary GET."""
        assert not ConditionalValidators()
        assert ConditionalValidators(etag='"v1"')

    def test_they_are_read_back_case_insensitively(self) -> None:
        """Header case is not guaranteed by anything; httpx may give us either."""
        validators = ConditionalValidators.from_headers({"ETag": '"v1"', "Last-Modified": "X"})
        assert validators.etag == '"v1"'
        assert validators.last_modified == "X"

    def test_absent_headers_produce_empty_validators(self) -> None:
        assert not ConditionalValidators.from_headers({})
        assert not ConditionalValidators.from_headers(None)


class TestARefusalIsNotATransientFailure:
    """A 403 is an answer. Retrying it is the beginning of evasion."""

    @pytest.mark.parametrize("status", [401, 403])
    def test_a_refusal_is_blocked_and_never_retried(self, status: int) -> None:
        error = classify_status(status)
        assert isinstance(error, FetchBlockedError)
        assert error.retryable is False
        assert error.code == "access_denied"
        assert error.status_code == status

    def test_the_reason_says_it_was_recorded_not_retried(self) -> None:
        """An operator reading this must not think we gave up by accident."""
        assert "not retried" in classify_status(403).reason

    @pytest.mark.parametrize("status", [404, 410])
    def test_a_missing_page_is_gone_and_never_retried(self, status: int) -> None:
        error = classify_status(status)
        assert isinstance(error, FetchGoneError)
        assert error.retryable is False
        assert error.code == "gone"

    def test_an_unknown_client_error_is_not_retried_either(self) -> None:
        """418 will not start working because we asked a second time."""
        error = classify_status(418)
        assert error.retryable is False
        assert error.code == "client_error"

    @pytest.mark.parametrize("status", [500, 502, 503, 504])
    def test_a_server_error_is_worth_retrying(self, status: int) -> None:
        error = classify_status(status)
        assert error.retryable is True
        assert error.code == "server_error"

    def test_blocked_and_gone_are_still_fetch_failures(self) -> None:
        """Existing `except FetchFailedError` handlers must keep catching them."""
        assert isinstance(classify_status(403), FetchFailedError)
        assert isinstance(classify_status(404), FetchFailedError)


class TestRateLimitingIsObeyedOnTheServersTerms:
    """429 means the site told us its terms. We use its number, not ours."""

    def test_a_429_is_retryable_and_carries_the_wait(self) -> None:
        error = classify_status(429, retry_after="120")
        assert error.retryable is True
        assert error.code == "rate_limited"
        assert error.retry_after == 120.0

    def test_the_wait_appears_in_the_message(self) -> None:
        assert "120s" in classify_status(429, retry_after="120").reason

    def test_a_429_without_a_header_still_retries_on_our_own_backoff(self) -> None:
        error = classify_status(429)
        assert error.retryable is True
        assert error.retry_after is None


class TestParsingRetryAfter:
    """The header has two legal forms and real servers send both."""

    def test_delta_seconds(self) -> None:
        assert parse_retry_after("30") == 30.0

    def test_an_http_date_becomes_a_wait_from_now(self) -> None:
        now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
        later = now + timedelta(seconds=90)
        header = later.strftime("%a, %d %b %Y %H:%M:%S GMT")
        assert parse_retry_after(header, now=now) == pytest.approx(90.0, abs=1.0)

    def test_a_date_in_the_past_waits_zero_not_a_negative_time(self) -> None:
        now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
        past = (now - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        assert parse_retry_after(past, now=now) == 0.0

    @pytest.mark.parametrize("value", [None, "", "   ", "soon", "not-a-date"])
    def test_unusable_values_fall_back_to_our_own_backoff(self, value: str | None) -> None:
        """None means "use your own backoff", which is safer than retrying at once."""
        assert parse_retry_after(value) is None
