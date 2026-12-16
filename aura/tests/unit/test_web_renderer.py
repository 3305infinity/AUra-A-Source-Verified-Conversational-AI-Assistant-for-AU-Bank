"""Headless rendering: availability and policy.

No test here launches a browser. The security-relevant part of rendering is
the *decision* about each request, and `_gate_allows` is factored out so that
decision can be tested without Chromium — otherwise it would only be checked
in an environment nobody runs.

Phase 2 ships rendering as an unexercised capability. That is stated in
`docs/provider-decisions.md` and reflected here: there is no test asserting
that a JavaScript page renders correctly, because no such run has been
performed.
"""

from __future__ import annotations

import pytest

from app.services.ingestion.web.allowlist import Allowlist, AllowlistEntry
from app.services.ingestion.web.renderer import (
    RenderRefusedError,
    RenderUnavailableError,
    _check_render_policy,
    _gate_allows,
    render_page,
    rendering_available,
)

APPROVED = Allowlist(entries=(AllowlistEntry(domain="example.com", include_subdomains=True),))
PERMITTED = frozenset({"www.example.com"})


class TestAvailability:
    def test_rendering_is_disabled_by_default(self, test_settings):
        available, reason = rendering_available(test_settings)
        assert available is False
        assert "AURA_WEB_RENDER_PROVIDER" in reason

    def test_the_reason_names_the_missing_precondition(self, test_settings):
        """An operator must be able to tell "off" from "not installed"."""
        settings = test_settings.model_copy(update={"web_render_provider": "playwright"})
        available, reason = rendering_available(settings)
        if not available:
            assert "playwright" in reason.lower()
            assert "install" in reason.lower()

    async def test_rendering_while_disabled_raises_rather_than_returning_empty(self, test_settings):
        """An empty page and "we cannot render" are different facts.

        Conflating them is the Phase 0 failure this codebase exists to avoid.
        """
        with pytest.raises(RenderUnavailableError):
            await render_page("https://www.example.com/x", test_settings)


class TestNavigationPolicy:
    """A browser must not be a way around the plain fetcher's checks."""

    def test_an_unapproved_domain_is_refused(self, test_settings):
        with pytest.raises(RenderRefusedError):
            _check_render_policy("https://evil.test/x", test_settings, APPROVED)

    def test_an_approved_domain_is_accepted(self, test_settings):
        result = _check_render_policy("https://www.example.com/fees", test_settings, APPROVED)
        assert result.host == "www.example.com"

    def test_a_private_address_is_refused_even_if_approved(self, test_settings):
        """Approval of a domain is not approval of an internal address."""
        allowlist = Allowlist(entries=(AllowlistEntry(domain="127.0.0.1"),))
        with pytest.raises(RenderRefusedError) as exc:
            _check_render_policy("http://127.0.0.1/x", test_settings, allowlist)
        assert "non-public" in str(exc.value)

    def test_a_login_page_is_refused(self, test_settings):
        with pytest.raises(RenderRefusedError):
            _check_render_policy(
                "https://www.example.com/netbanking/login", test_settings, APPROVED
            )

    def test_a_non_http_scheme_is_refused(self, test_settings):
        with pytest.raises(RenderRefusedError):
            _check_render_policy("file:///etc/passwd", test_settings, APPROVED)

    def test_no_allowlist_argument_means_the_configured_one_not_no_check(self, test_settings):
        """Omitting the allowlist must fail closed, not open.

        `test_settings` points at a path with no allowlist file, so the loaded
        allowlist is empty and nothing is renderable.
        """
        with pytest.raises(RenderRefusedError) as exc:
            _check_render_policy("https://www.example.com/x", test_settings, None)
        assert "allowlist" in str(exc.value).lower()


class TestSubRequestGate:
    """Every request the browser makes, including each redirect hop."""

    def test_a_same_host_document_request_is_allowed(self):
        assert _gate_allows("https://www.example.com/page", PERMITTED, "document") is True

    def test_an_off_host_script_is_blocked(self):
        """An injected `<script src>` pointing off-domain stops here."""
        assert _gate_allows("https://evil.test/payload.js", PERMITTED, "script") is False

    def test_a_redirect_to_instance_metadata_is_blocked(self):
        """The browser follows redirects itself; each hop re-enters this gate."""
        assert (
            _gate_allows("http://169.254.169.254/latest/meta-data/", PERMITTED, "document") is False
        )

    def test_a_permitted_host_resolving_privately_is_blocked(self):
        """DNS rebinding: resolution is re-checked per request, not just once."""
        assert _gate_allows("http://localhost/x", frozenset({"localhost"}), "document") is False

    def test_heavy_resource_types_are_blocked(self):
        for resource_type in ("image", "media", "font", "stylesheet"):
            assert _gate_allows("https://www.example.com/a", PERMITTED, resource_type) is False

    def test_an_unparseable_url_is_blocked(self):
        assert _gate_allows("javascript:alert(1)", PERMITTED, "document") is False

    def test_a_data_url_is_blocked(self):
        assert _gate_allows("data:text/html,<script>x</script>", PERMITTED, "document") is False
