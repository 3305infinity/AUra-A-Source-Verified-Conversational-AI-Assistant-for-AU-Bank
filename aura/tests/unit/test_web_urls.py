"""URL canonicalisation, SSRF guards and the approved-source allowlist.

These are the tests that decide what AUra is allowed to fetch at all, so they
are written as refusals: the default answer is no, and each test names the one
condition that turns it into a yes.
"""

from __future__ import annotations

import pytest

from app.services.ingestion.web.allowlist import (
    Allowlist,
    AllowlistEntry,
    AllowlistError,
    clear_allowlist_cache,
    load_allowlist,
)
from app.services.ingestion.web.urls import (
    InvalidURLError,
    canonicalize_url,
    is_customer_specific,
    is_private_host,
    registrable_domain,
)


class TestCanonicalisation:
    def test_scheme_and_host_lowercase_but_path_does_not(self):
        """Hosts are case-insensitive; paths are not.

        Lowercasing `/Fees/NRI` could point at a different resource, or a 404.
        """
        result = canonicalize_url("HTTPS://WWW.Example.COM/Fees/NRI")
        assert result.url == "https://www.example.com/Fees/NRI"

    def test_default_ports_are_stripped(self):
        assert canonicalize_url("https://example.com:443/a").url == "https://example.com/a"
        assert canonicalize_url("http://example.com:80/a").url == "http://example.com/a"

    def test_non_default_port_is_kept(self):
        assert canonicalize_url("https://example.com:8443/a").url == "https://example.com:8443/a"

    def test_fragments_are_dropped(self):
        assert canonicalize_url("https://example.com/a#section-2").url == "https://example.com/a"

    def test_tracking_parameters_are_dropped_but_real_ones_survive(self):
        """Without this, the same page under two campaign links is two documents."""
        result = canonicalize_url("https://example.com/p?utm_source=mail&gclid=xyz&product=savings")
        assert result.url == "https://example.com/p?product=savings"

    def test_query_parameters_are_sorted_for_a_stable_identity(self):
        first = canonicalize_url("https://example.com/p?b=2&a=1")
        second = canonicalize_url("https://example.com/p?a=1&b=2")
        assert first.url == second.url

    @pytest.mark.parametrize(
        "url",
        [
            "ftp://example.com/x",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "data:text/html,<script>",
            "gopher://example.com/",
        ],
    )
    def test_non_http_schemes_are_refused(self, url):
        with pytest.raises(InvalidURLError):
            canonicalize_url(url)

    def test_embedded_credentials_are_refused(self):
        """`user:pass@host` is a classic way to disguise the real host."""
        with pytest.raises(InvalidURLError):
            canonicalize_url("https://aubank.in@evil.example/x")

    def test_control_characters_are_refused(self):
        with pytest.raises(InvalidURLError):
            canonicalize_url("https://example.com/a\r\nHost: evil")


class TestCustomerSpecificPages:
    @pytest.mark.parametrize(
        "url",
        [
            "https://example.com/login",
            "https://example.com/netbanking/dashboard",
            "https://example.com/account/statement",
            "https://example.com/customer/profile",
            "https://example.com/my-account",
            "https://example.com/signin?next=/x",
        ],
    )
    def test_authenticated_areas_are_recognised(self, url):
        """Never crawl a login or account page, even on an approved domain."""
        assert is_customer_specific(url) is True

    @pytest.mark.parametrize(
        "url",
        [
            "https://example.com/savings-account/interest-rates",
            "https://example.com/service-charges",
            "https://example.com/fixed-deposit",
        ],
    )
    def test_public_product_pages_are_not_flagged(self, url):
        assert is_customer_specific(url) is False


class TestSSRFGuards:
    @pytest.mark.parametrize(
        "host",
        [
            "localhost",
            "127.0.0.1",
            "0.0.0.0",  # noqa: S104 - a test input, not a bind address
            "10.0.0.5",
            "192.168.1.1",
            "172.16.0.1",
            "169.254.169.254",  # cloud instance metadata
            "::1",
            "fd00::1",
        ],
    )
    def test_private_and_loopback_addresses_are_refused(self, host):
        assert is_private_host(host) is True

    def test_an_unresolvable_host_is_treated_as_private(self):
        """Fail closed: if we cannot prove an address is public, refuse it."""
        assert is_private_host("no-such-host.invalid") is True

    def test_registrable_domain_strips_www_only(self):
        """Documented as a `www.` strip, not a public-suffix implementation.

        Safety does not depend on it: allowlist matching compares the full host
        with an explicit `include_subdomains` flag.
        """
        assert registrable_domain("WWW.Example.com") == "example.com"
        assert registrable_domain("a.b.example.com") == "a.b.example.com"


class TestAllowlist:
    def test_an_empty_allowlist_permits_nothing(self):
        """The whole point of the design: default deny, not default allow."""
        decision = Allowlist(entries=()).check("https://www.example.com/fees")
        assert decision.allowed is False
        assert "allowlist" in decision.reason.lower()

    def test_an_approved_url_is_permitted(self):
        allowlist = Allowlist(
            entries=(AllowlistEntry(domain="example.com", include_subdomains=True),)
        )
        assert allowlist.check("https://www.example.com/fees").allowed is True

    def test_an_unapproved_domain_is_refused(self):
        allowlist = Allowlist(
            entries=(AllowlistEntry(domain="example.com", include_subdomains=True),)
        )
        assert allowlist.check("https://evil.test/fees").allowed is False

    def test_a_lookalike_suffix_does_not_match(self):
        """`notexample.com` must not match an `example.com` entry."""
        allowlist = Allowlist(
            entries=(AllowlistEntry(domain="example.com", include_subdomains=True),)
        )
        assert allowlist.check("https://notexample.com/x").allowed is False

    def test_subdomains_are_refused_when_not_opted_in(self):
        allowlist = Allowlist(
            entries=(AllowlistEntry(domain="example.com", include_subdomains=False),)
        )
        assert allowlist.check("https://example.com/x").allowed is True
        assert allowlist.check("https://sub.example.com/x").allowed is False

    def test_a_login_page_on_an_approved_domain_is_still_refused(self):
        """Domain approval is not blanket approval. This is the layered check."""
        allowlist = Allowlist(
            entries=(AllowlistEntry(domain="example.com", include_subdomains=True),)
        )
        decision = allowlist.check("https://www.example.com/netbanking/login")
        assert decision.allowed is False

    def test_a_path_prefix_restricts_within_an_approved_domain(self):
        allowlist = Allowlist(
            entries=(
                AllowlistEntry(
                    domain="example.com",
                    include_subdomains=False,
                    path_prefixes=("/rates/",),
                ),
            )
        )
        assert allowlist.check("https://example.com/rates/fd").allowed is True
        assert allowlist.check("https://example.com/careers").allowed is False


class TestAllowlistLoading:
    def test_a_missing_file_yields_an_empty_allowlist_not_an_open_one(self, tmp_path):
        """A deployment that forgot to mount the config crawls nothing."""
        allowlist = load_allowlist(tmp_path / "absent.yaml")
        assert allowlist.entries == ()
        assert allowlist.check("https://www.example.com/").allowed is False

    def test_a_valid_file_loads(self, tmp_path):
        path = tmp_path / "sources.yaml"
        path.write_text(
            "approved_sources:\n"
            "  - domain: example.com\n"
            "    include_subdomains: true\n"
            "    note: synthetic test fixture\n",
            encoding="utf-8",
        )
        allowlist = load_allowlist(path)
        assert allowlist.check("https://www.example.com/x").allowed is True

    def test_malformed_yaml_raises_rather_than_silently_allowing(self, tmp_path):
        path = tmp_path / "bad.yaml"
        path.write_text("approved_sources:\n  - not_a_domain: true\n", encoding="utf-8")
        with pytest.raises(AllowlistError):
            load_allowlist(path)

    def test_the_shipped_example_contains_no_real_urls(self):
        """We must not ship guesses about which AU Bank pages are approved."""
        from pathlib import Path

        example = Path(__file__).resolve().parents[2] / "config" / "approved_sources.example.yaml"
        text = example.read_text(encoding="utf-8")
        active = [
            line for line in text.splitlines() if line.strip() and not line.strip().startswith("#")
        ]
        assert "aubank" not in " ".join(active).lower()

    def teardown_method(self):
        clear_allowlist_cache()
