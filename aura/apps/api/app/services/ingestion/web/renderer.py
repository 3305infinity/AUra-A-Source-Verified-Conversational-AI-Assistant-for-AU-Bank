"""Optional headless-browser rendering.

Most AU Bank informational pages — fee schedules, product descriptions, FAQ
pages — are served as HTML and need no browser. A small number genuinely
hydrate their content with JavaScript, and for those `httpx` returns a shell
with no text.

This module is the selective fallback for that case only, per Step 5
("Playwright only as a selective fallback for pages that genuinely require
rendering"). It is **disabled by default**: `web_render_provider` is
`"disabled"`, and even when switched to `"playwright"` it requires the `render`
extra (`pip install aura-api[render]`) plus a one-time
`playwright install chromium`. Neither happens implicitly.

Why not render everything? A headless browser executes the page's JavaScript.
That is a far larger attack surface than parsing bytes, and we are deliberately
treating every fetched page as untrusted. Rendering is therefore opt-in,
per-source, and hardened:

* No same-process credential reuse — a fresh context per page, no storage state.
* Navigation is pinned to the URL the fetcher already cleared; the route handler
  aborts any sub-request to a host outside the allowlist, so an injected
  `<script src="https://attacker/">` cannot fire.
* A hard timeout and a hard content cap.
* Downloads, geolocation, permissions and dialogs are all refused.

`RenderUnavailableError` is raised when Playwright is not installed or not enabled —
callers must surface that as PROVIDER_UNAVAILABLE, never as an empty page. A
blank result and "we cannot render right now" are different facts (see
`ingestion/base.py`).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.ingestion.web.allowlist import Allowlist, get_allowlist
from app.services.ingestion.web.urls import (
    CanonicalURL,
    InvalidURLError,
    canonicalize_url,
    is_private_host,
)

logger = get_logger(__name__)

#: Resource types never worth downloading for text extraction.
_BLOCKED_RESOURCE_TYPES = frozenset(
    {"image", "media", "font", "stylesheet", "websocket", "manifest", "eventsource"}
)


class RenderUnavailableError(RuntimeError):
    """Rendering was requested but cannot be performed in this deployment."""


class RenderFailedError(RuntimeError):
    """The page was rendered but did not complete successfully."""


@dataclass(frozen=True, slots=True)
class RenderResult:
    url: str
    html: str
    status_code: int | None
    truncated: bool = False


def rendering_available(settings: Settings) -> tuple[bool, str]:
    """Report whether rendering can run, and why not when it cannot.

    Returned as a reason string rather than a bare bool so operators and the
    `/health/ready` payload can say *which* precondition is missing.
    """
    if settings.web_render_provider == "disabled":
        return False, (
            "Headless rendering is disabled. Set AURA_WEB_RENDER_PROVIDER=playwright "
            "to enable it."
        )
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False, (
            "Playwright is not installed. Install the optional extra with "
            "'pip install aura-api[render]' and run 'playwright install chromium'."
        )
    return True, "available"


class RenderRefusedError(RuntimeError):
    """Rendering this URL is refused by policy. Not a transport failure."""


def _check_render_policy(url: str, settings: Settings, allowlist: Allowlist | None) -> CanonicalURL:
    """Allowlist then SSRF, reusing the same functions as the plain fetcher.

    Passing `allowlist=None` loads the configured one rather than skipping the
    check: an empty or missing allowlist then refuses everything, which is the
    failure direction we want.
    """
    try:
        canonical = canonicalize_url(url)
    except InvalidURLError as exc:
        raise RenderRefusedError(f"URL is not renderable: {exc}") from exc

    effective = allowlist if allowlist is not None else get_allowlist(settings.crawl_allowlist_path)
    decision = effective.check(canonical.url)
    if not decision.allowed:
        raise RenderRefusedError(decision.reason)

    if is_private_host(canonical.host):
        raise RenderRefusedError(
            f"Host '{canonical.host}' resolves to a non-public address, or could "
            "not be resolved. Refusing to render."
        )
    return canonical


def _gate_allows(url: str, permitted: frozenset[str], resource_type: str) -> bool:
    """Whether the browser may issue this request.

    Extracted from the route handler so it is testable without launching a
    browser — the decision is the security-relevant part, and it should not
    require Chromium to verify.
    """
    try:
        target = canonicalize_url(url)
    except InvalidURLError:
        return False
    if target.host not in permitted:
        # An injected script tag or a redirect pointing off-domain stops here.
        return False
    if resource_type in _BLOCKED_RESOURCE_TYPES:
        return False
    # Re-resolved per request: DNS can change between the initial check and a
    # later sub-request, which is exactly how a rebinding attack works.
    return not is_private_host(target.host)


async def render_page(
    url: str,
    settings: Settings,
    *,
    allowlist: Allowlist | None = None,
    allowed_hosts: frozenset[str] | None = None,
) -> RenderResult:
    """Render `url` in a headless browser and return its settled HTML.

    Policy is the same as `WebFetcher.check_policy` and uses the same
    functions — allowlist first, then the SSRF guard. A browser must not be a
    way around the checks the plain fetcher applies; if anything it needs them
    more, because it will also issue sub-requests of its own.

    `allowed_hosts` restricts those sub-requests. When None, only the navigated
    host itself is permitted — the conservative default.
    """
    available, reason = rendering_available(settings)
    if not available:
        raise RenderUnavailableError(reason)

    canonical = _check_render_policy(url, settings, allowlist)
    permitted = allowed_hosts if allowed_hosts is not None else frozenset({canonical.host})
    max_bytes = settings.crawl_max_response_bytes
    timeout_ms = settings.web_render_timeout_seconds * 1000

    from playwright.async_api import async_playwright

    async with async_playwright() as playwright_api:
        browser = await playwright_api.chromium.launch(
            headless=True,
            args=["--disable-dev-shm-usage", "--no-sandbox"],
        )
        try:
            context = await browser.new_context(
                user_agent=settings.crawl_user_agent,
                java_script_enabled=True,
                accept_downloads=False,
                bypass_csp=False,
                locale="en-IN",
            )
            # Nothing persists between pages: no cookies, no storage, no
            # credentials that a later page could reuse.
            await context.clear_cookies()

            async def _gate(route, request) -> None:  # type: ignore[no-untyped-def]
                """Decide every request the browser makes, including redirects.

                The browser follows redirects itself, and each hop arrives here
                as a fresh request — so this is also the redirect re-check that
                `WebFetcher` performs by hand. A 302 onto an internal address
                is refused at the same point an injected script tag is.
                """
                if not _gate_allows(request.url, permitted, request.resource_type):
                    await route.abort()
                    return
                await route.continue_()

            await context.route("**/*", _gate)

            page = await context.new_page()
            page.on("dialog", lambda dialog: dialog.dismiss())

            try:
                response = await page.goto(
                    canonical.url, wait_until="networkidle", timeout=timeout_ms
                )
            except Exception as exc:  # playwright raises its own error types
                raise RenderFailedError(
                    f"Rendering did not complete within "
                    f"{settings.web_render_timeout_seconds}s: {type(exc).__name__}"
                ) from exc

            html = await page.content()
            status = response.status if response is not None else None
        finally:
            await browser.close()

    truncated = False
    encoded = html.encode("utf-8", errors="replace")
    if len(encoded) > max_bytes:
        html = encoded[:max_bytes].decode("utf-8", errors="ignore")
        truncated = True

    logger.info(
        "page_rendered",
        host=canonical.host,
        status_code=status,
        bytes=len(encoded),
        truncated=truncated,
    )
    return RenderResult(url=canonical.url, html=html, status_code=status, truncated=truncated)
