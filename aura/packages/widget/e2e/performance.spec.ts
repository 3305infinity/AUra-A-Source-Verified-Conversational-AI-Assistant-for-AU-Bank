import { writeFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { ask, openPanel } from './helpers';

/**
 * Measured, not estimated.
 *
 * Every number this file asserts is also written to
 * `e2e/performance.json` so the report quotes measurements rather than
 * adjectives. The budgets are deliberately loose: they are there to catch a
 * regression of a different order of magnitude, not to fail on a busy laptop.
 *
 * These are development-build numbers from a local server over loopback. They
 * are not a claim about production, where a CDN, compression and real latency
 * all apply.
 */

type Measurement = Record<string, number | string>;
const measured: Measurement[] = [];

function record(name: string, values: Measurement): void {
  measured.push({ name, ...values });
}

test.afterAll(() => {
  writeFileSync(
    new URL('./performance.json', import.meta.url),
    JSON.stringify({ measuredAt: new Date().toISOString(), measurements: measured }, null, 2),
  );
});

test('the script-tag bundle is small and is the only asset', async ({ page }) => {
  const assets: { url: string; bytes: number }[] = [];
  page.on('response', async (response) => {
    const url = response.url();
    if (!url.includes('/dist/') && !url.endsWith('.js')) return;
    try {
      assets.push({ url, bytes: (await response.body()).length });
    } catch {
      /* a redirect or a cancelled request has no body */
    }
  });

  await page.goto('/demo.html');
  await expect(page.locator('.launcher')).toBeVisible();

  const scripts = assets.filter((a) => a.url.endsWith('.js'));
  expect(scripts, 'more than one script was loaded').toHaveLength(1);

  const bytes = scripts[0].bytes;
  record('bundle', { file: 'dist/aura.js', bytes });

  // The main React application is ~1 MB. The point of the widget is that a
  // customer's page never pays for it.
  expect(bytes).toBeLessThan(60_000);
});

test('the launcher is on screen quickly and the page is not blocked', async ({ page }) => {
  await page.goto('/demo.html');
  await expect(page.locator('.launcher')).toBeVisible();

  const timing = await page.evaluate(() => {
    const nav = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming;
    const script = performance
      .getEntriesByType('resource')
      .find((entry) => entry.name.endsWith('aura.js')) as PerformanceResourceTiming | undefined;
    return {
      domContentLoadedMs: Math.round(nav.domContentLoadedEventEnd - nav.startTime),
      loadMs: Math.round(nav.loadEventEnd - nav.startTime),
      scriptFetchMs: script ? Math.round(script.responseEnd - script.startTime) : -1,
      transferBytes: script ? script.transferSize : -1,
    };
  });

  record('load', timing);

  expect(timing.domContentLoadedMs).toBeLessThan(3000);
  expect(timing.scriptFetchMs).toBeLessThan(2000);
});

test('initialising a second instance costs little', async ({ page }) => {
  await page.goto('/demo.html');
  await expect(page.locator('.launcher')).toBeVisible();

  const { syncMs } = await page.evaluate(() => {
    const host = document.querySelector('div[data-aura-widget]') as HTMLElement;
    const id = host.getAttribute('data-aura-widget')!;
    const api = (document.querySelector('script[data-aura-api]') as HTMLScriptElement).dataset
      .auraApi!;
    const box = document.createElement('div');
    document.body.append(box);

    const started = performance.now();
    // `init` returns a handle synchronously; the network happens after.
    (window as any).AuraWidget.init({ widgetId: id, apiBaseUrl: api, container: box });
    return { syncMs: performance.now() - started };
  });

  record('init', { synchronousMs: Math.round(syncMs * 100) / 100 });

  // The host's own script must not be stalled by the widget mounting.
  expect(syncMs).toBeLessThan(50);
});

test('destroy releases the DOM it created', async ({ page }) => {
  await page.goto('/demo.html');
  await openPanel(page);
  await ask(page, 'What is the annual fee?');

  const before = await page.evaluate(() => {
    const host = document.querySelector('div[data-aura-widget]') as HTMLElement;
    return {
      shadowNodes: host.shadowRoot!.querySelectorAll('*').length,
      documentNodes: document.querySelectorAll('*').length,
    };
  });

  await page.evaluate(() => (window as any).AuraWidget.destroyAll());

  const after = await page.evaluate(() => ({
    hosts: document.querySelectorAll('div[data-aura-widget]').length,
    documentNodes: document.querySelectorAll('*').length,
    instances: (window as any).AuraWidget.count,
  }));

  record('destroy', {
    shadowNodesBefore: before.shadowNodes,
    documentNodesBefore: before.documentNodes,
    documentNodesAfter: after.documentNodes,
  });

  expect(after.hosts).toBe(0);
  expect(after.instances).toBe(0);
  // The one element the widget added to the host document is gone.
  expect(after.documentNodes).toBeLessThan(before.documentNodes);
});

test('a slow connection still reaches an answer', async ({ page, context }) => {
  // 400 kbit/s down, 400ms round trip: a bad 3G connection.
  const session = await context.newCDPSession(page);
  await session.send('Network.emulateNetworkConditions', {
    offline: false,
    downloadThroughput: (400 * 1024) / 8,
    uploadThroughput: (400 * 1024) / 8,
    latency: 400,
  });

  const started = Date.now();
  await page.goto('/demo.html');
  await expect(page.locator('.launcher')).toBeVisible({ timeout: 30_000 });
  const launcherMs = Date.now() - started;

  await openPanel(page);
  const asked = Date.now();
  await ask(page, 'What is the annual fee?');

  record('slowNetwork', {
    profile: '400kbps / 400ms RTT',
    launcherVisibleMs: launcherMs,
    answerMs: Date.now() - asked,
  });

  await expect(page.locator('.msg--assistant').last().locator('.msg__text')).not.toBeEmpty();
});
