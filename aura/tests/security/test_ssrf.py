"""SSRF: what happens when the pre-flight DNS check is defeated.

The fetcher's other tests mock HTTP with `respx`, which is the right tool for
policy questions — is this domain approved, is this redirect followed — and the
wrong tool here. A mocked transport opens no socket, so it can say nothing
about *which address was actually connected to*, and the whole point of DNS
rebinding is that the address connected to differs from the address that was
validated. `WebFetcher._verify_peer` returns early when there is no
`network_stream`, so under `respx` it does not run at all.

So this file opens a real listening socket on loopback and makes a real
connection to it. Nothing leaves the machine.

The attack being modelled
-------------------------
`check_policy` resolves the hostname and refuses non-public addresses. httpx
then resolves the same hostname *again* when it opens the socket. Two
independent lookups, and an attacker who controls DNS for the name can answer
the first with a public address and the second with 127.0.0.1 — the pre-flight
check passes and the connection lands inside the network.

`defeated_preflight` below reproduces exactly that by stubbing `is_private_host`
to return False while the URL really does point at loopback. The stub is not a
convenience that waves the test past a control: it *is* the attack, expressed
as the only thing the attacker actually controls, which is the answer the first
lookup gets. Everything after it — allowlist, connection, peer check — runs
unmodified.

What these tests may be cited for: that a connection to a non-public address is
refused before its body is read. What they may not: that no request was sent.
One was — `test_the_request_still_reached_the_server` asserts that residual
outright rather than leaving it to a comment nobody runs.
"""

from __future__ import annotations

import asyncio

import pytest

from app.services.ingestion.web.allowlist import Allowlist, AllowlistEntry
from app.services.ingestion.web.fetcher import (
    DomainRateLimiter,
    FetchRefusedError,
    WebFetcher,
)
from app.services.ingestion.web.robots import RobotsCache, RobotsVerdict

#: Served by the loopback victim. If the peer check ever fails to fire, this
#: string reaches the caller, and the assertions below name it.
INTERNAL_BODY = b"<html><body><p>internal-service-secret</p></body></html>"


class AllowAllRobots(RobotsCache):
    """robots.txt is a separate control, tested separately."""

    async def check(self, url, *, client=None):  # type: ignore[override]
        return RobotsVerdict(allowed=True, reason="test override")


@pytest.fixture
async def victim():
    """A real HTTP server on 127.0.0.1. Yields (port, requests_received).

    It answers one well-formed 200 so that a failure of the defence shows up as
    a *successful fetch of internal content* — loud and unambiguous — rather
    than as a connection error that could be mistaken for the control working.
    """
    received: list[bytes] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            received.append(await reader.read(2048))
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/html\r\n"
                b"Content-Length: " + str(len(INTERNAL_BODY)).encode() + b"\r\n"
                b"\r\n" + INTERNAL_BODY
            )
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            # The fetcher closing the socket on refusal is the expected
            # outcome here, not a server error.
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        yield port, received


@pytest.fixture
def fetcher(test_settings, victim):
    port, _ = victim
    settings = test_settings.model_copy(
        update={"crawl_min_interval_seconds": 0.0, "crawl_respect_robots": False}
    )
    # The loopback host is explicitly approved, so the allowlist is not what
    # refuses these fetches. Without this the tests would pass for the wrong
    # reason and prove nothing about the peer check.
    allowlist = Allowlist(entries=(AllowlistEntry(domain="127.0.0.1"),))
    web = WebFetcher(
        settings,
        allowlist=allowlist,
        rate_limiter=DomainRateLimiter(0.0),
        robots=AllowAllRobots(user_agent="test", timeout=1.0),
    )
    return web, f"http://127.0.0.1:{port}/rates"


@pytest.fixture
def defeated_preflight(monkeypatch):
    """Make the pre-flight DNS check pass for a host that is really loopback.

    This is the attacker's capability and nothing more: control over what the
    first DNS lookup returns.
    """
    monkeypatch.setattr(
        "app.services.ingestion.web.fetcher.is_private_host",
        lambda host: False,
    )


class TestDNSRebinding:
    async def test_the_preflight_check_alone_would_have_let_this_through(
        self, fetcher, defeated_preflight
    ):
        """Establishes that the stub really does defeat the first check.

        Without this, the refusal tests below prove nothing: the refusal could
        be coming from `check_policy` rather than from the peer check, and the
        rebinding path would be silently untested.
        """
        web, url = fetcher
        assert web.check_policy(url) == url

    async def test_a_connection_to_loopback_is_refused(self, fetcher, defeated_preflight):
        web, url = fetcher
        with pytest.raises(FetchRefusedError) as exc:
            await web.fetch(url)
        assert exc.value.code == "ssrf_blocked_peer"

    async def test_the_internal_response_body_never_comes_back(self, fetcher, defeated_preflight):
        """The victim answers 200 with content; none of it may reach a caller."""
        web, url = fetcher
        with pytest.raises(FetchRefusedError) as exc:
            await web.fetch(url)
        assert b"internal-service-secret" not in str(exc.value).encode()

    async def test_the_request_still_reached_the_server(self, fetcher, victim, defeated_preflight):
        """The residual risk, asserted rather than described.

        This control refuses the *response*. The GET was already on the wire
        when it fired, so a rebinding attacker still gets one request to an
        internal address. Closing that needs connect-by-validated-IP; see
        `WebFetcher._verify_peer` and docs/security-model.md.

        If this ever starts failing, the defence has moved earlier and the test
        should be rewritten to assert the stronger property — not deleted.
        """
        _, received = victim
        web, url = fetcher
        with pytest.raises(FetchRefusedError):
            await web.fetch(url)

        assert received, "expected the request to have been sent; see the docstring"
        assert b"GET /rates" in received[0]
        # What the attacker does *not* get: no credential rode along with it,
        # and no session state accumulated from earlier fetches.
        lowered = received[0].lower()
        assert b"authorization:" not in lowered
        assert b"cookie:" not in lowered

    async def test_without_the_attack_the_preflight_check_refuses_first(self, fetcher):
        """The two checks are independent; neither is masking the other.

        Same loopback URL, same approved allowlist, but no DNS control — the
        refusal now carries `ssrf_blocked`, from `check_policy`.
        """
        web, url = fetcher
        with pytest.raises(FetchRefusedError) as exc:
            await web.fetch(url)
        assert exc.value.code == "ssrf_blocked"

    async def test_nothing_is_sent_when_the_preflight_check_refuses(self, fetcher, victim):
        _, received = victim
        web, url = fetcher
        with pytest.raises(FetchRefusedError):
            await web.fetch(url)
        assert received == []
