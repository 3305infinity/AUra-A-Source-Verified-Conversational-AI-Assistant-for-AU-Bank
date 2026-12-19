import { expect, test } from '@playwright/test';
import { openPanel, readDemo } from './helpers';

/**
 * What the widget does when the network, the backend or the host's CSP is
 * against it.
 *
 * The rule being tested throughout: a failure is shown in words a customer
 * can act on, and a failure never leaves a launcher that opens onto nothing.
 *
 * The 429 case is served by `page.route` rather than by hammering the real
 * limiter. The limiter itself is tested for real against the API in
 * `tests/security/test_widget_security.py::TestRateLimiting`; what only a
 * browser can show is what the person on the page then sees.
 */

function pageWith(widgetId: string, apiBaseUrl: string, csp?: string): string {
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8" />
${csp ? `<meta http-equiv="Content-Security-Policy" content="${csp}" />` : ''}
<title>CSP host</title></head>
<body><h1>Host</h1>
<script src="/dist/aura.js" data-aura-widget="${widgetId}" data-aura-api="${apiBaseUrl}"></script>
</body></html>`;
}

test.describe('a backend that will not answer', () => {
  test('a failed configuration load renders no launcher at all', async ({ page }) => {
    await page.route('**/widget/*/config', (route) => route.fulfill({ status: 500, body: '{}' }));

    const warnings: string[] = [];
    page.on('console', (message) => {
      if (message.type() === 'warning' || message.type() === 'error') warnings.push(message.text());
    });

    await page.goto('/demo.html');
    await page.waitForTimeout(1500);

    // A launcher that opens onto a permanent error invites someone to ask a
    // bank a question and then silently drops it.
    await expect(page.locator('.launcher')).toHaveCount(0);
    await expect(page.locator('div[data-aura-widget]')).toHaveCount(0);
    expect(warnings.join(' ')).toContain('AuraWidget');
  });

  test('a message that fails offers a retry that works', async ({ page }) => {
    await page.goto('/demo.html');
    await openPanel(page);

    let failed = false;
    await page.route('**/messages', async (route) => {
      if (!failed) {
        failed = true;
        await route.abort('failed');
        return;
      }
      await route.continue();
    });

    await page.locator('.composer textarea').fill('What is the annual fee?');
    await page.locator('.composer button').click();

    const error = page.locator('.error');
    await expect(error).toBeVisible();
    const text = await error.innerText();
    expect(text.length).toBeGreaterThan(10);

    await error.locator('button').click();
    await expect(page.locator('.status')).toHaveCount(0, { timeout: 45_000 });
    await expect(page.locator('.error')).toHaveCount(0);
    await expect(page.locator('.msg--assistant').last().locator('.msg__text')).not.toBeEmpty();
  });

  test('a rate-limited answer says so and does not offer a pointless retry', async ({ page }) => {
    await page.goto('/demo.html');
    await openPanel(page);

    await page.route('**/messages', (route) =>
      route.fulfill({
        status: 429,
        headers: { 'content-type': 'application/json', 'retry-after': '30' },
        body: JSON.stringify({
          error: { code: 'rate_limited', message: 'Too many requests.', correlation_id: 'x' },
        }),
      }),
    );

    await page.locator('.composer textarea').fill('What is the annual fee?');
    await page.locator('.composer button').click();

    const error = page.locator('.error');
    await expect(error).toBeVisible();
    // Retrying immediately would just be refused again.
    await expect(error.locator('button')).toHaveCount(0);
  });

  test('a server error is not reported as being offline', async ({ page }) => {
    await page.goto('/demo.html');
    await openPanel(page);
    await page.route('**/messages', (route) => route.fulfill({ status: 503, body: '{}' }));

    await page.locator('.composer textarea').fill('What is the annual fee?');
    await page.locator('.composer button').click();

    const text = (await page.locator('.error').innerText()).toLowerCase();
    expect(text).not.toContain('internet');
    expect(text).not.toContain('offline');
  });
});

test.describe('Content-Security-Policy', () => {
  test('a CSP that allows the script and the API lets the widget work', async ({ page }) => {
    const { widgetId, apiBaseUrl } = await readDemo(page);
    const csp = [
      "default-src 'none'",
      "script-src 'self'",
      // The stylesheet is injected into the shadow root as a <style> element.
      "style-src 'unsafe-inline'",
      `connect-src ${apiBaseUrl}`,
      "img-src https: data:",
    ].join('; ');

    await page.route('**/csp-ok.html', (route) =>
      route.fulfill({ contentType: 'text/html', body: pageWith(widgetId, apiBaseUrl, csp) }),
    );

    await page.goto('/csp-ok.html');

    await expect(page.locator('.launcher')).toBeVisible();
    await openPanel(page);
    await expect(page.locator('.composer textarea')).toBeVisible();
  });

  test('a CSP that blocks the API fails visibly rather than silently', async ({ page }) => {
    const { widgetId, apiBaseUrl } = await readDemo(page);
    const violations: string[] = [];
    page.on('console', (message) => {
      if (/Content Security Policy|Refused to connect/i.test(message.text())) {
        violations.push(message.text());
      }
    });

    await page.route('**/csp-blocked.html', (route) =>
      route.fulfill({
        contentType: 'text/html',
        body: pageWith(widgetId, apiBaseUrl, "script-src 'self'; connect-src 'self'"),
      }),
    );

    await page.goto('/csp-blocked.html');
    await page.waitForTimeout(1500);

    // The configuration request is blocked by the browser, so the widget
    // removes itself instead of showing a launcher that cannot work.
    await expect(page.locator('.launcher')).toHaveCount(0);
    expect(violations.length, 'the CSP did not actually block anything').toBeGreaterThan(0);
  });
});

test.describe('slow and hostile networks', () => {
  test('a slow answer shows a thinking state rather than nothing', async ({ page }) => {
    await page.goto('/demo.html');
    await openPanel(page);

    await page.route('**/messages', async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 3000));
      await route.continue();
    });

    await page.locator('.composer textarea').fill('What is the annual fee?');
    await page.locator('.composer button').click();

    await expect(page.locator('.status')).toBeVisible();
    // The input is disabled while a question is in flight, so a second one
    // cannot be queued behind the first.
    await expect(page.locator('.composer textarea')).toBeDisabled();

    await expect(page.locator('.status')).toHaveCount(0, { timeout: 60_000 });
    await expect(page.locator('.composer textarea')).toBeEnabled();
  });

  test('a dropped connection mid-answer does not wedge the composer', async ({ page }) => {
    await page.goto('/demo.html');
    await openPanel(page);

    await page.route('**/messages', (route) => route.abort('connectionrefused'));

    await page.locator('.composer textarea').fill('What is the annual fee?');
    await page.locator('.composer button').click();

    await expect(page.locator('.error')).toBeVisible();
    await expect(page.locator('.composer textarea')).toBeEnabled();
  });
});
