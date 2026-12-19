import { expect, type Page } from '@playwright/test';

/**
 * Shared helpers for the browser suite.
 *
 * The widget id and API base URL are read out of the generated demo page
 * rather than hard-coded, so `scripts/widget_demo.py --setup` is the single
 * source of truth and a regenerated widget does not silently test nothing.
 */

export type Demo = { widgetId: string; apiBaseUrl: string };

export async function readDemo(page: Page): Promise<Demo> {
  const response = await page.request.get('/demo.html');
  expect(response.ok(), 'the demo page is not being served').toBeTruthy();
  const html = await response.text();

  const widgetId = /data-aura-widget="([^"]+)"/.exec(html)?.[1];
  const apiBaseUrl = /data-aura-api="([^"]+)"/.exec(html)?.[1];

  expect(
    widgetId && widgetId !== 'REPLACE_WITH_YOUR_WIDGET_ID',
    'run: .venv/Scripts/python.exe scripts/widget_demo.py --setup --api-port 8001',
  ).toBeTruthy();

  return { widgetId: widgetId!, apiBaseUrl: apiBaseUrl! };
}

/** Open the panel and wait for it to be interactive. */
export async function openPanel(page: Page): Promise<void> {
  await page.locator('.launcher').click();
  await expect(page.locator('.panel')).toBeVisible();
  await expect(page.locator('.composer textarea')).toBeVisible();
}

/**
 * Ask a question and wait for the reply.
 *
 * Waits on the thinking indicator disappearing rather than on a fixed delay:
 * a real retrieval plus a real embedding call takes as long as it takes, and
 * a sleep would make this suite flaky on a cold model.
 */
export async function ask(page: Page, question: string): Promise<void> {
  const before = await page.locator('.msg--assistant').count();
  await page.locator('.composer textarea').fill(question);
  await page.locator('.composer button').click();
  await expect(page.locator('.msg--assistant')).toHaveCount(before + 1, { timeout: 45_000 });
  await expect(page.locator('.status')).toHaveCount(0, { timeout: 45_000 });
}

/** The most recent assistant turn. The welcome bubble is also `.msg--assistant`. */
export function lastAnswer(page: Page) {
  return page.locator('.msg--assistant').last();
}
