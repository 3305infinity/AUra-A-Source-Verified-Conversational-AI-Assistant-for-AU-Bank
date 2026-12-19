import { expect, test } from '@playwright/test';
import { ask, openPanel, readDemo } from './helpers';

/**
 * Host-page isolation, measured in a real browser.
 *
 * `demo-hostile.html` is a host page written to break an un-isolated widget:
 * `box-sizing: content-box !important` on everything, a 9px root font,
 * uppercase dashed buttons, rotated form controls, and a click handler that
 * throws. jsdom computes none of that, so these assertions can only be made
 * here.
 *
 * Nothing in this file claims universal browser compatibility. It claims that
 * these properties hold in the Chromium build Playwright ships, on this page.
 */

test.beforeEach(async ({ page }) => {
  await page.goto('/demo-hostile.html');
  await expect(page.locator('.launcher')).toBeVisible();
});

test.describe('host CSS does not reach into the widget', () => {
  test('the aggressive box-sizing reset does not apply inside', async ({ page }) => {
    const hostButton = page.locator('#host-button');
    await expect(hostButton).toHaveCSS('box-sizing', 'content-box');

    // `* { box-sizing: content-box !important }` on the host page cannot
    // cross the shadow boundary, so the widget keeps its own.
    await expect(page.locator('.launcher')).toHaveCSS('box-sizing', 'border-box');
  });

  test('forced uppercase and dashed borders stop at the boundary', async ({ page }) => {
    await expect(page.locator('#host-button')).toHaveCSS('text-transform', 'uppercase');

    await expect(page.locator('.launcher')).toHaveCSS('text-transform', 'none');
    expect(await page.locator('.launcher').evaluate((n) => getComputedStyle(n).borderStyle)).not.toBe(
      'dashed',
    );
  });

  test('the 9px root font does not shrink the widget', async ({ page }) => {
    const rootPx = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize));
    expect(rootPx).toBe(9);

    await openPanel(page);
    const panelPx = await page
      .locator('.composer textarea')
      .evaluate((n) => parseFloat(getComputedStyle(n).fontSize));

    // 16px is the floor that stops iOS Safari zooming on focus, and it is
    // well clear of anything a `rem` on a 9px root would produce.
    expect(panelPx).toBeGreaterThanOrEqual(15);
  });

  test('the host font does not leak in', async ({ page }) => {
    const host = await page.locator('body').evaluate((n) => getComputedStyle(n).fontFamily);
    expect(host.toLowerCase()).toContain('comic sans');

    const widget = await page.locator('.launcher').evaluate((n) => getComputedStyle(n).fontFamily);
    expect(widget.toLowerCase()).not.toContain('comic sans');
  });
});

test.describe('widget CSS does not reach out to the host', () => {
  test('host elements keep the styles the host gave them', async ({ page }) => {
    await openPanel(page);

    // The widget stylesheet styles `button`, `ul`, `p` and `a` by tag. If any
    // of it escaped, these would change.
    await expect(page.locator('#host-button')).toHaveCSS('text-transform', 'uppercase');
    // 0.3em of the host's own button font size, whatever that computes to.
    const spacing = await page
      .locator('#host-button')
      .evaluate((n) => parseFloat(getComputedStyle(n).letterSpacing));
    expect(spacing).toBeGreaterThan(3);
    await expect(page.locator('main h1')).toHaveCSS('font-size', '27px');
  });

  test('the widget adds nothing to the host DOM but one element', async ({ page }) => {
    const summary = await page.evaluate(() => {
      const hosts = Array.from(document.querySelectorAll('div[data-aura-widget]'));
      return {
        count: hosts.length,
        lightChildren: hosts.map((h) => h.children.length),
        hasShadow: hosts.map((h) => Boolean(h.shadowRoot)),
        styleTagsInHead: document.head.querySelectorAll('style').length,
      };
    });

    expect(summary.count).toBe(1);
    // Everything renders in the shadow root; the light DOM stays empty.
    expect(summary.lightChildren).toEqual([0]);
    expect(summary.hasShadow).toEqual([true]);
    // The host page ships exactly one <style>. The widget must not add one.
    expect(summary.styleTagsInHead).toBe(1);
  });
});

test.describe('host JavaScript cannot take the widget down', () => {
  test('an exception thrown by the host page leaves the widget working', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));

    await page.locator('#host-button').click();
    await expect(page.locator('#host-status')).not.toBeEmpty();
    expect(pageErrors.join(' ')).toContain('deliberate host-page error');

    await openPanel(page);
    await ask(page, 'What is the annual fee?');

    await expect(page.locator('.msg--assistant').last().locator('.msg__text')).not.toBeEmpty();
  });

  test('a host page that redefines fetch does not break the widget', async ({ page }) => {
    // Some tag managers wrap `fetch`. The widget must survive a wrapper that
    // forwards correctly, which is the common case.
    await page.evaluate(() => {
      const original = window.fetch;
      (window as any).__wrapped = 0;
      window.fetch = (...args: Parameters<typeof fetch>) => {
        (window as any).__wrapped += 1;
        return original(...args);
      };
    });

    await openPanel(page);
    await ask(page, 'What is the annual fee?');

    expect(await page.evaluate(() => (window as any).__wrapped)).toBeGreaterThan(0);
    await expect(page.locator('.msg--assistant').last().locator('.msg__text')).not.toBeEmpty();
  });
});

test.describe('instances are independent', () => {
  test('two widgets on one page keep separate conversations', async ({ page }) => {
    const { widgetId, apiBaseUrl } = await readDemo(page);

    await page.evaluate(
      ([id, api]) => {
        const box = document.createElement('div');
        box.id = 'second-host';
        document.body.append(box);
        (window as any).AuraWidget.init({
          widgetId: id,
          apiBaseUrl: api,
          container: box,
          startOpen: true,
        });
      },
      [widgetId, apiBaseUrl],
    );

    await expect(page.locator('div[data-aura-widget]')).toHaveCount(2);
    await expect(page.locator('#second-host .panel')).toBeVisible();

    // Ask in the second one only.
    await page.locator('#second-host .composer textarea').fill('What is the annual fee?');
    await page.locator('#second-host .composer button').click();
    await expect(page.locator('#second-host .msg--user')).toHaveCount(1, { timeout: 45_000 });
    await expect(page.locator('#second-host .status')).toHaveCount(0, { timeout: 45_000 });

    // The first one has not seen a thing.
    await page.locator('.launcher').first().click();
    await expect(page.locator('[data-aura-inline]')).toHaveCount(1);
    const firstPanel = page.locator('[data-aura-widget]:not(:has(#second-host))').first();
    expect(await firstPanel.locator('.msg--user').count()).toBe(0);
  });

  test('destroy removes everything and re-init does not duplicate', async ({ page }) => {
    await openPanel(page);

    await page.evaluate(() => (window as any).AuraWidget.destroyAll());

    await expect(page.locator('div[data-aura-widget]')).toHaveCount(0);
    expect(await page.evaluate(() => (window as any).AuraWidget.count)).toBe(0);

    const { widgetId, apiBaseUrl } = await readDemo(page);
    await page.evaluate(
      ([id, api]) => (window as any).AuraWidget.init({ widgetId: id, apiBaseUrl: api }),
      [widgetId, apiBaseUrl],
    );

    await expect(page.locator('.launcher')).toHaveCount(1);
    expect(await page.evaluate(() => (window as any).AuraWidget.count)).toBe(1);
  });
});
