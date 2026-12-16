"""robots.txt policy.

The asymmetry is the design decision worth testing: a *missing* robots.txt
means permitted (the standard says so), but an *unreadable* one means refused.
Silence is consent; a locked door is not.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from app.services.ingestion.web.robots import RobotsCache

AGENT = "AUraBot/0.2"


@pytest.fixture
def robots():
    return RobotsCache(user_agent=AGENT, timeout=2.0)


@pytest.fixture
async def client():
    async with httpx.AsyncClient() as http:
        yield http


class TestVerdicts:
    @respx.mock
    async def test_a_missing_robots_txt_permits_crawling(self, robots, client):
        respx.get("https://www.example.com/robots.txt").mock(return_value=httpx.Response(404))
        verdict = await robots.check("https://www.example.com/rates", client=client)
        assert verdict.allowed is True

    @respx.mock
    async def test_an_allowed_path_is_permitted(self, robots, client):
        respx.get("https://www.example.com/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        )
        verdict = await robots.check("https://www.example.com/rates", client=client)
        assert verdict.allowed is True

    @respx.mock
    async def test_a_disallowed_path_is_refused(self, robots, client):
        respx.get("https://www.example.com/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        )
        verdict = await robots.check("https://www.example.com/private/x", client=client)
        assert verdict.allowed is False
        assert "robots" in verdict.reason.lower()

    @respx.mock
    async def test_a_full_disallow_is_honoured(self, robots, client):
        respx.get("https://www.example.com/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        )
        verdict = await robots.check("https://www.example.com/anything", client=client)
        assert verdict.allowed is False

    @respx.mock
    async def test_an_unreachable_robots_txt_refuses(self, robots, client):
        """Fail closed: we could not establish permission, so we do not assume it."""
        respx.get("https://www.example.com/robots.txt").mock(side_effect=httpx.ConnectError("boom"))
        verdict = await robots.check("https://www.example.com/rates", client=client)
        assert verdict.allowed is False

    @respx.mock
    async def test_a_server_error_on_robots_txt_refuses(self, robots, client):
        respx.get("https://www.example.com/robots.txt").mock(return_value=httpx.Response(503))
        verdict = await robots.check("https://www.example.com/rates", client=client)
        assert verdict.allowed is False

    @respx.mock
    async def test_a_forbidden_robots_txt_refuses_the_whole_site(self, robots, client):
        respx.get("https://www.example.com/robots.txt").mock(return_value=httpx.Response(403))
        verdict = await robots.check("https://www.example.com/rates", client=client)
        assert verdict.allowed is False

    @respx.mock
    async def test_crawl_delay_is_reported(self, robots, client):
        respx.get("https://www.example.com/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nCrawl-delay: 7\nDisallow:\n")
        )
        verdict = await robots.check("https://www.example.com/rates", client=client)
        assert verdict.allowed is True
        assert verdict.crawl_delay == 7.0

    @respx.mock
    async def test_a_rule_naming_our_product_token_applies(self, robots, client):
        """`urllib.robotparser` matches on the token before the `/`.

        Our UA is `AUraBot/0.2 (+...)`, so a site writing `User-agent: AUraBot`
        reaches us. A site writing the full version string would not — which is
        why operators should be told to use the bare token.
        """
        respx.get("https://www.example.com/robots.txt").mock(
            return_value=httpx.Response(
                200,
                text="User-agent: *\nDisallow:\n\nUser-agent: AUraBot\nDisallow: /rates\n",
            )
        )
        verdict = await robots.check("https://www.example.com/rates", client=client)
        assert verdict.allowed is False


class TestCaching:
    @respx.mock
    async def test_robots_txt_is_fetched_once_per_origin(self, robots, client):
        route = respx.get("https://www.example.com/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        )
        for path in ("/a", "/b", "/c"):
            await robots.check(f"https://www.example.com{path}", client=client)
        assert route.call_count == 1

    @respx.mock
    async def test_different_origins_are_cached_separately(self, robots, client):
        respx.get("https://a.example.com/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        )
        respx.get("https://b.example.com/robots.txt").mock(return_value=httpx.Response(404))
        assert (await robots.check("https://a.example.com/x", client=client)).allowed is False
        assert (await robots.check("https://b.example.com/x", client=client)).allowed is True
