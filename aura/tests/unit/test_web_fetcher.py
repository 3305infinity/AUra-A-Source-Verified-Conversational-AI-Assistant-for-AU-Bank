"""Fetcher policy: what AUra will and will not retrieve.

All HTTP here is mocked with `respx`. No test in this file touches the network,
and none names a real AU Bank URL — `example.com` is reserved for exactly this
(RFC 2606).

The emphasis is on the refusals. A fetcher that retrieves the right page is
ordinary; one that refuses a redirect onto 169.254.169.254 is the point.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from app.services.ingestion.web.allowlist import Allowlist, AllowlistEntry
from app.services.ingestion.web.fetcher import (
    DomainRateLimiter,
    FetchFailedError,
    FetchRefusedError,
    WebFetcher,
)
from app.services.ingestion.web.robots import RobotsCache

APPROVED = Allowlist(entries=(AllowlistEntry(domain="example.com", include_subdomains=True),))

PAGE = b"<html><head><title>Service Charges</title></head><body><p>Hello.</p></body></html>"

#: A documentation-range address (RFC 5737) that `ipaddress` treats as global.
PUBLIC_IP = "93.184.216.34"


@pytest.fixture(autouse=True)
def no_real_dns(monkeypatch):
    """Resolve test hosts without touching a DNS server.

    `is_private_host` calls `socket.getaddrinfo`, which in a unit test means a
    real network round trip per URL — slow, and it makes the suite's result
    depend on the machine's resolver. Hosts under `example.com` resolve to a
    public address here; everything else keeps its real (usually failing)
    resolution, so the fail-closed path is still exercised.
    """
    import socket as socket_module

    from app.services.ingestion.web import urls as urls_module

    real = socket_module.getaddrinfo

    def fake(host, port, *args, **kwargs):
        if isinstance(host, str) and (host == "example.com" or host.endswith(".example.com")):
            return [(socket_module.AF_INET, socket_module.SOCK_STREAM, 6, "", (PUBLIC_IP, 443))]
        return real(host, port, *args, **kwargs)

    monkeypatch.setattr(urls_module.socket, "getaddrinfo", fake)


class AllowAllRobots(RobotsCache):
    """Robots is tested separately; these tests isolate fetcher policy."""

    async def check(self, url, *, client=None):  # type: ignore[override]
        from app.services.ingestion.web.robots import RobotsVerdict

        return RobotsVerdict(allowed=True, reason="test override")


@pytest.fixture
def fetcher(test_settings):
    settings = test_settings.model_copy(
        update={"crawl_min_interval_seconds": 0.0, "crawl_max_redirects": 3}
    )
    return WebFetcher(
        settings,
        allowlist=APPROVED,
        rate_limiter=DomainRateLimiter(0.0),
        robots=AllowAllRobots(user_agent="test", timeout=1.0),
    )


@pytest.fixture
async def http():
    """One client for the whole test, as a crawl run uses one for its pages.

    Building an `AsyncClient` loads the CA bundle and constructs an SSL
    context — about a second each time. Sharing it is both what production
    does and what keeps these tests quick.
    """
    async with httpx.AsyncClient(follow_redirects=False) as client:
        yield client


class TestPolicyChecks:
    def test_an_unapproved_domain_is_refused_before_any_request(self, fetcher):
        with pytest.raises(FetchRefusedError) as exc:
            fetcher.check_policy("https://not-approved.test/page")
        assert exc.value.code == "not_approved"

    def test_a_login_path_is_refused_even_on_an_approved_domain(self, fetcher):
        with pytest.raises(FetchRefusedError) as exc:
            fetcher.check_policy("https://www.example.com/netbanking/login")
        assert exc.value.code == "not_approved"

    def test_a_private_address_is_refused(self, fetcher):
        allowlist = Allowlist(entries=(AllowlistEntry(domain="localhost"),))
        local = WebFetcher(
            fetcher._settings,
            allowlist=allowlist,
            rate_limiter=DomainRateLimiter(0.0),
            robots=AllowAllRobots(user_agent="test", timeout=1.0),
        )
        with pytest.raises(FetchRefusedError) as exc:
            local.check_policy("http://localhost/x")
        assert exc.value.code == "ssrf_blocked"

    def test_a_non_http_scheme_is_refused(self, fetcher):
        with pytest.raises(FetchRefusedError) as exc:
            fetcher.check_policy("file:///etc/passwd")
        assert exc.value.code == "invalid_url"


class TestFetching:
    @respx.mock
    async def test_an_approved_page_is_fetched(self, fetcher, http):
        respx.get("https://www.example.com/charges").mock(
            return_value=httpx.Response(
                200, content=PAGE, headers={"content-type": "text/html; charset=utf-8"}
            )
        )
        result = await fetcher.fetch("https://www.example.com/charges", client=http)
        assert result.status_code == 200
        assert result.is_html
        assert result.content == PAGE
        assert len(result.raw_sha256) == 64

    @respx.mock
    async def test_cookies_are_not_recorded(self, fetcher, http):
        """A crawl must not accumulate session state or store Set-Cookie."""
        respx.get("https://www.example.com/charges").mock(
            return_value=httpx.Response(
                200,
                content=PAGE,
                headers={
                    "content-type": "text/html",
                    "set-cookie": "session=secret; Path=/",
                },
            )
        )
        result = await fetcher.fetch("https://www.example.com/charges", client=http)
        assert "set-cookie" not in {k.lower() for k in result.headers}
        assert "secret" not in str(result.headers)

    @respx.mock
    async def test_an_unsupported_content_type_is_refused(self, fetcher, http):
        respx.get("https://www.example.com/app.exe").mock(
            return_value=httpx.Response(
                200, content=b"MZ\x90\x00", headers={"content-type": "application/octet-stream"}
            )
        )
        with pytest.raises(FetchRefusedError) as exc:
            await fetcher.fetch("https://www.example.com/app.exe", client=http)
        assert exc.value.code == "unsupported_content_type"

    @respx.mock
    async def test_an_oversized_declared_response_is_refused(self, fetcher, http):
        respx.get("https://www.example.com/big").mock(
            return_value=httpx.Response(
                200,
                content=b"x",
                headers={"content-type": "text/html", "content-length": "999999999"},
            )
        )
        with pytest.raises(FetchRefusedError) as exc:
            await fetcher.fetch("https://www.example.com/big", client=http)
        assert exc.value.code == "response_too_large"

    @respx.mock
    async def test_a_lying_content_length_does_not_defeat_the_cap(self, test_settings, http):
        """The streaming counter is the real limit, not the declared length."""
        settings = test_settings.model_copy(
            update={"crawl_min_interval_seconds": 0.0, "crawl_max_response_bytes": 1024}
        )
        fetcher = WebFetcher(
            settings,
            allowlist=APPROVED,
            rate_limiter=DomainRateLimiter(0.0),
            robots=AllowAllRobots(user_agent="test", timeout=1.0),
        )
        respx.get("https://www.example.com/liar").mock(
            return_value=httpx.Response(
                200,
                content=b"x" * 50_000,
                headers={"content-type": "text/html", "content-length": "10"},
            )
        )
        with pytest.raises(FetchRefusedError) as exc:
            await fetcher.fetch("https://www.example.com/liar", client=http)
        assert exc.value.code == "response_too_large"

    @respx.mock
    async def test_a_server_error_is_a_retryable_failure_not_a_refusal(self, fetcher, http):
        """503 is transient; it must not be recorded as "this source is banned"."""
        respx.get("https://www.example.com/down").mock(return_value=httpx.Response(503))
        with pytest.raises(FetchFailedError) as exc:
            await fetcher.fetch("https://www.example.com/down", client=http)
        assert exc.value.status_code == 503


class TestRedirects:
    @respx.mock
    async def test_a_redirect_within_the_allowlist_is_followed(self, fetcher, http):
        respx.get("https://www.example.com/old").mock(
            return_value=httpx.Response(301, headers={"location": "/new"})
        )
        respx.get("https://www.example.com/new").mock(
            return_value=httpx.Response(200, content=PAGE, headers={"content-type": "text/html"})
        )
        result = await fetcher.fetch("https://www.example.com/old", client=http)
        assert result.status_code == 200
        assert result.final_url == "https://www.example.com/new"
        assert result.redirects == ("https://www.example.com/new",)

    @respx.mock
    async def test_a_redirect_off_the_allowlist_is_refused(self, fetcher, http):
        """An approved page must not become a door to an unapproved one."""
        respx.get("https://www.example.com/jump").mock(
            return_value=httpx.Response(302, headers={"location": "https://evil.test/payload"})
        )
        with pytest.raises(FetchRefusedError) as exc:
            await fetcher.fetch("https://www.example.com/jump", client=http)
        assert exc.value.code == "not_approved"

    @respx.mock
    async def test_a_redirect_to_a_private_address_is_refused(self, fetcher, http):
        """The SSRF case that matters: redirect to cloud instance metadata."""
        allowlist = Allowlist(
            entries=(
                AllowlistEntry(domain="example.com", include_subdomains=True),
                # Even explicitly approving the metadata host must not help:
                # the SSRF guard runs after the allowlist, not instead of it.
                AllowlistEntry(domain="169.254.169.254"),
            )
        )
        permissive = WebFetcher(
            fetcher._settings,
            allowlist=allowlist,
            rate_limiter=DomainRateLimiter(0.0),
            robots=AllowAllRobots(user_agent="test", timeout=1.0),
        )
        respx.get("https://www.example.com/ssrf").mock(
            return_value=httpx.Response(
                302, headers={"location": "http://169.254.169.254/latest/meta-data/"}
            )
        )
        with pytest.raises(FetchRefusedError) as exc:
            await permissive.fetch("https://www.example.com/ssrf", client=http)
        assert exc.value.code == "ssrf_blocked"

    @respx.mock
    async def test_a_redirect_to_a_login_page_is_refused(self, fetcher, http):
        respx.get("https://www.example.com/rates").mock(
            return_value=httpx.Response(302, headers={"location": "/netbanking/login"})
        )
        with pytest.raises(FetchRefusedError):
            await fetcher.fetch("https://www.example.com/rates", client=http)

    @respx.mock
    async def test_a_redirect_loop_is_bounded(self, fetcher, http):
        respx.get("https://www.example.com/loop").mock(
            return_value=httpx.Response(302, headers={"location": "/loop"})
        )
        with pytest.raises(FetchRefusedError) as exc:
            await fetcher.fetch("https://www.example.com/loop", client=http)
        assert exc.value.code == "too_many_redirects"


class TestRateLimiter:
    async def test_the_first_request_to_a_domain_is_not_delayed(self):
        limiter = DomainRateLimiter(5.0)
        assert await limiter.acquire("example.com") == 0.0

    async def test_a_second_request_waits(self):
        limiter = DomainRateLimiter(0.05)
        await limiter.acquire("example.com")
        waited = await limiter.acquire("example.com")
        assert waited > 0

    async def test_different_domains_do_not_block_each_other(self):
        limiter = DomainRateLimiter(5.0)
        await limiter.acquire("a.example.com")
        assert await limiter.acquire("b.example.com") == 0.0


class TestRateLimiterIsActuallyShared:
    """Regression: the limiter must survive across WebFetcher instances.

    `CrawlService` is constructed once per job and used to build its own
    `WebFetcher`, which built its own `DomainRateLimiter`. Each job therefore
    started with empty pacing state and fetched immediately. 195 queued crawls
    went out in a burst, the target site answered 403, and every job entered
    retry — an outage we caused ourselves, which looked like the site blocking
    us. These tests fail if the sharing is ever undone.
    """

    def test_two_fetchers_share_one_limiter(self, test_settings):
        a = WebFetcher(test_settings)
        b = WebFetcher(test_settings)
        assert a._rate_limiter is b._rate_limiter

    def test_two_fetchers_share_one_robots_cache(self, test_settings):
        a = WebFetcher(test_settings)
        b = WebFetcher(test_settings)
        assert a._robots is b._robots

    async def test_pacing_state_carries_between_fetcher_instances(self, test_settings):
        """The property that actually matters, not just object identity."""
        paced = test_settings.model_copy(update={"crawl_min_interval_seconds": 5.0})
        first = WebFetcher(paced)
        await first._rate_limiter.acquire("paced.example.com")

        second = WebFetcher(paced)
        remaining = second._rate_limiter.seconds_until_available("paced.example.com")
        assert remaining > 0, "a fresh fetcher must inherit the domain's pacing state"

    def test_an_injected_limiter_still_wins(self, test_settings):
        """Tests must be able to opt out; sharing is the default, not a rule."""
        own = DomainRateLimiter(0.0)
        assert WebFetcher(test_settings, rate_limiter=own)._rate_limiter is own
