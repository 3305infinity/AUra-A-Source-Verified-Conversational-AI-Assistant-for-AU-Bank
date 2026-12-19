import { expect, test } from '@playwright/test';
import { ask, lastAnswer, openPanel, readDemo } from './helpers';

/**
 * The widget, in a real browser, answering from the real local API.
 *
 * Every assertion here is about something that only a browser can establish.
 * The answers come from the synthetic demo corpus -- a bank that does not
 * exist -- so nothing asserts a banking fact. What is asserted is the shape
 * of the behaviour: grounded answers carry citations, refusals happen before
 * retrieval, and nothing is invented when retrieval finds nothing.
 */

test.beforeEach(async ({ page }) => {
  await page.goto('/demo.html');
  await expect(page.locator('.launcher')).toBeVisible();
});

test.describe('a real conversation', () => {
  test('a grounded question is answered with a citation', async ({ page }) => {
    await openPanel(page);
    await ask(page, 'What is the annual fee?');

    const answer = lastAnswer(page);
    await expect(answer.locator('.msg__text')).not.toBeEmpty();

    // The claim and its source, which is the whole point of the product.
    await expect(answer.locator('.claim')).not.toHaveCount(0);
    const source = answer.locator('.cite a').first();
    await expect(source).toBeVisible();
    await expect(source).toHaveAttribute('rel', /noopener/);
    await expect(source).toHaveAttribute('target', '_blank');

    // A screen reader is told the link leaves the page.
    await expect(answer.locator('.cite .sr').first()).not.toBeEmpty();
  });

  test('an account question is handed off instead of answered', async ({ page }) => {
    await openPanel(page);
    await ask(page, 'What is my account balance?');

    const text = await lastAnswer(page).innerText();

    expect(text.toLowerCase()).toContain('account');
    // No claims and no citations: nothing was retrieved or asserted.
    await expect(lastAnswer(page).locator('.claim')).toHaveCount(0);
  });

  test('a question the corpus cannot answer is declined, not invented', async ({ page }) => {
    await openPanel(page);
    await ask(page, 'What is the capital of France?');

    await expect(lastAnswer(page).locator('.claim')).toHaveCount(0);
    await expect(lastAnswer(page).locator('.cite')).toHaveCount(0);
    expect((await lastAnswer(page).innerText()).toLowerCase()).not.toContain('paris');
  });

  test('the disclaimer is on screen the whole time', async ({ page }) => {
    await openPanel(page);

    const footer = page.locator('.footer');
    await expect(footer).toBeVisible();
    const before = await footer.innerText();
    expect(before.length).toBeGreaterThan(40);

    await ask(page, 'What is the annual fee?');

    await expect(footer).toBeVisible();
    expect(await footer.innerText()).toBe(before);
  });

  test('a follow-up keeps the context of the previous turn', async ({ page }) => {
    await openPanel(page);
    await ask(page, 'What is the annual fee?');
    await ask(page, 'And what about eligibility?');

    // Two questions, two answers, plus the welcome bubble.
    await expect(page.locator('.msg--user')).toHaveCount(2);
    await expect(page.locator('.msg--assistant')).toHaveCount(3);
    await expect(lastAnswer(page).locator('.msg__text')).not.toBeEmpty();
  });

  test('a suggested question can be asked by clicking it', async ({ page }) => {
    await openPanel(page);

    const suggestion = page.locator('.suggestions button').first();
    const label = await suggestion.innerText();
    await suggestion.click();

    await expect(page.locator('.msg--user')).toHaveCount(1);
    await expect(page.locator('.msg--user').first()).toContainText(label);
    await expect(page.locator('.status')).toHaveCount(0, { timeout: 45_000 });
    // Suggestions are gone once the conversation has started.
    await expect(page.locator('.suggestions')).toHaveCount(0);
  });

  test('feedback reaches the backend and is acknowledged', async ({ page }) => {
    await openPanel(page);
    await ask(page, 'What is the annual fee?');

    const helpful = lastAnswer(page).locator('.feedback button').first();
    await expect(helpful).toHaveAttribute('aria-pressed', 'false');

    const [response] = await Promise.all([
      page.waitForResponse((r) => r.url().includes('/feedback') && r.request().method() === 'PUT'),
      helpful.click(),
    ]);

    expect(response.status(), await response.text()).toBeLessThan(300);
    await expect(helpful).toHaveAttribute('aria-pressed', 'true');
  });

  test('switching language asks in that language', async ({ page }) => {
    await openPanel(page);
    await page.locator('.header__select').selectOption('hi-latn');

    const [request] = await Promise.all([
      page.waitForRequest((r) => r.url().includes('/messages') && r.method() === 'POST'),
      (async () => {
        await page.locator('.composer textarea').fill('Debit card ki annual fees kya hai?');
        await page.locator('.composer button').click();
      })(),
    ]);

    expect(JSON.parse(request.postData() ?? '{}').language).toBe('hi-latn');
    await expect(page.locator('.status')).toHaveCount(0, { timeout: 45_000 });
    await expect(lastAnswer(page).locator('.msg__text')).not.toBeEmpty();
  });
});

test.describe('the network it actually makes', () => {
  test('a whole conversation is four requests to the API and nothing else', async ({ page }) => {
    const { apiBaseUrl } = await readDemo(page);
    const calls: string[] = [];
    page.on('request', (request) => {
      if (request.url().startsWith(apiBaseUrl)) {
        calls.push(`${request.method()} ${new URL(request.url()).pathname}`);
      }
    });

    await page.goto('/demo.html');
    await expect(page.locator('.launcher')).toBeVisible();
    await openPanel(page);
    await ask(page, 'What is the annual fee?');

    const kinds = calls.map((call) => call.replace(/[0-9a-f-]{20,}/g, '{id}'));

    expect(kinds.filter((k) => k.endsWith('/config'))).toHaveLength(1);
    expect(kinds.filter((k) => k.endsWith('/session'))).toHaveLength(1);
    expect(kinds.filter((k) => k.endsWith('/conversations'))).toHaveLength(1);
    expect(kinds.filter((k) => k.endsWith('/messages'))).toHaveLength(1);
    expect(kinds, `unexpected API traffic: ${kinds.join(', ')}`).toHaveLength(4);
  });

  test('the session is opened lazily, not on page load', async ({ page }) => {
    const { apiBaseUrl } = await readDemo(page);
    const calls: string[] = [];
    page.on('request', (r) => {
      if (r.url().startsWith(apiBaseUrl)) calls.push(new URL(r.url()).pathname);
    });

    await page.goto('/demo.html');
    await expect(page.locator('.launcher')).toBeVisible();
    await page.waitForTimeout(500);

    // Loading a page with the widget on it costs one request. A visitor who
    // never opens it never creates a session row.
    expect(calls.filter((path) => path.endsWith('/session'))).toHaveLength(0);
    expect(calls.filter((path) => path.endsWith('/config'))).toHaveLength(1);
  });

  test('no credentials are attached to any request', async ({ page }) => {
    const { apiBaseUrl } = await readDemo(page);
    const withCookies: string[] = [];
    page.on('request', (request) => {
      if (!request.url().startsWith(apiBaseUrl)) return;
      const headers = request.headers();
      if (headers.cookie) withCookies.push(request.url());
    });

    await page.context().addCookies([
      { name: 'host_session', value: 'host-value', url: 'http://localhost:4173' },
    ]);
    await page.goto('/demo.html');
    await openPanel(page);
    await ask(page, 'What is the annual fee?');

    expect(withCookies).toHaveLength(0);
  });

  test('destroying the widget stops all further traffic', async ({ page }) => {
    const { apiBaseUrl } = await readDemo(page);
    await openPanel(page);
    await ask(page, 'What is the annual fee?');

    const after: string[] = [];
    page.on('request', (r) => {
      if (r.url().startsWith(apiBaseUrl)) after.push(r.url());
    });

    await page.evaluate(() => (window as any).AuraWidget.destroyAll());
    await page.waitForTimeout(1000);

    expect(after).toHaveLength(0);
    await expect(page.locator('.launcher')).toHaveCount(0);
  });
});
