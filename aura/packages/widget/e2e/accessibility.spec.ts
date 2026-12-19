import { expect, test } from '@playwright/test';
import { ask, openPanel } from './helpers';

/**
 * Keyboard operation, focus management, announcements and viewports.
 *
 * Viewport behaviour and focus order are the two things a unit test cannot
 * check at all: jsdom has no layout, so `getBoundingClientRect` is all zeros
 * and `document.activeElement` after a Tab is meaningless.
 *
 * The viewports are the four the brief names. Each is checked for the two
 * failures that actually ruin a widget on a phone: a panel that runs off the
 * screen, and a widget that gives the host page a horizontal scrollbar.
 */

const VIEWPORTS = [
  { name: 'desktop 1440x900', width: 1440, height: 900 },
  { name: 'tablet 768x1024', width: 768, height: 1024 },
  { name: 'phone 390x844', width: 390, height: 844 },
  { name: 'narrow 320x568', width: 320, height: 568 },
];

test.describe('keyboard', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/demo.html');
    await expect(page.locator('.launcher')).toBeVisible();
  });

  test('the launcher is reachable by Tab and opens with Enter', async ({ page }) => {
    await page.keyboard.press('Tab');

    // The demo page has no focusable content before the widget, so the first
    // Tab lands on the launcher. Verified through the shadow boundary.
    const onLauncher = await page.evaluate(() => {
      const host = document.querySelector('div[data-aura-widget]') as HTMLElement;
      return host.shadowRoot?.activeElement?.className ?? '';
    });
    expect(onLauncher).toContain('launcher');

    await page.keyboard.press('Enter');
    await expect(page.locator('.panel')).toBeVisible();
  });

  test('opening moves focus into the panel and Escape brings it back', async ({ page }) => {
    await openPanel(page);

    const insidePanel = await page.evaluate(() => {
      const host = document.querySelector('div[data-aura-widget]') as HTMLElement;
      const active = host.shadowRoot?.activeElement;
      return Boolean(active && active.closest('.panel'));
    });
    expect(insidePanel, 'focus stayed outside the panel after opening').toBe(true);

    await page.keyboard.press('Escape');
    await expect(page.locator('.panel')).toHaveCount(0);

    const backOnLauncher = await page.evaluate(() => {
      const host = document.querySelector('div[data-aura-widget]') as HTMLElement;
      return host.shadowRoot?.activeElement?.className ?? '';
    });
    expect(backOnLauncher).toContain('launcher');
  });

  test('there is no keyboard trap: Tab eventually leaves the widget', async ({ page }) => {
    await openPanel(page);

    let escaped = false;
    for (let i = 0; i < 25; i += 1) {
      await page.keyboard.press('Tab');
      const stillInside = await page.evaluate(() => {
        const host = document.querySelector('div[data-aura-widget]') as HTMLElement;
        return document.activeElement === host && Boolean(host.shadowRoot?.activeElement);
      });
      if (!stillInside) {
        escaped = true;
        break;
      }
    }

    expect(escaped, 'focus never left the widget in 25 Tab presses').toBe(true);
  });

  test('the composer sends on Enter and newlines on Shift+Enter', async ({ page }) => {
    await openPanel(page);
    const box = page.locator('.composer textarea');

    await box.fill('one');
    await box.press('Shift+Enter');
    await box.type('two');
    expect(await box.inputValue()).toBe('one\ntwo');
    await expect(page.locator('.msg--user')).toHaveCount(0);

    await box.fill('What is the annual fee?');
    await box.press('Enter');
    await expect(page.locator('.msg--user')).toHaveCount(1);
  });

  test('every control has an accessible name', async ({ page }) => {
    await openPanel(page);

    const unnamed = await page.evaluate(() => {
      const host = document.querySelector('div[data-aura-widget]') as HTMLElement;
      const root = host.shadowRoot!;
      const controls = Array.from(root.querySelectorAll('button, select, textarea, a'));
      return controls
        .filter((node) => {
          const label =
            node.getAttribute('aria-label') ||
            node.getAttribute('title') ||
            (node.textContent ?? '').trim();
          return !label;
        })
        .map((node) => node.outerHTML.slice(0, 80));
    });

    expect(unnamed).toEqual([]);
  });

  test('a new answer is announced in a live region', async ({ page }) => {
    await openPanel(page);

    const live = page.locator('[aria-live="polite"]');
    await expect(live).toHaveCount(1);
    await expect(live).toHaveAttribute('role', 'status');

    await ask(page, 'What is the annual fee?');

    // The region existed before the message arrived -- a region inserted
    // along with its content is not announced by most screen readers.
    expect((await live.innerText()).trim().length).toBeGreaterThan(0);
  });

  test('the focused launcher has a visible focus indicator', async ({ page }) => {
    await page.keyboard.press('Tab');

    const outline = await page.locator('.launcher').evaluate((node) => {
      const style = getComputedStyle(node);
      return { width: style.outlineWidth, style: style.outlineStyle };
    });

    expect(outline.style).not.toBe('none');
    expect(parseFloat(outline.width)).toBeGreaterThan(0);
  });
});

test.describe('viewports', () => {
  for (const viewport of VIEWPORTS) {
    test(`the panel fits and does not overflow the page at ${viewport.name}`, async ({ page }) => {
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      await page.goto('/demo.html');
      await openPanel(page);

      const box = (await page.locator('.panel').boundingBox())!;
      expect(box).not.toBeNull();

      // Fully on screen, with a pixel of tolerance for sub-pixel layout.
      expect(box.x).toBeGreaterThanOrEqual(-1);
      expect(box.y).toBeGreaterThanOrEqual(-1);
      expect(box.x + box.width).toBeLessThanOrEqual(viewport.width + 1);
      expect(box.y + box.height).toBeLessThanOrEqual(viewport.height + 1);

      // The host page must not gain a horizontal scrollbar.
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow).toBeLessThanOrEqual(0);

      // The input is reachable without scrolling the panel away.
      await expect(page.locator('.composer textarea')).toBeInViewport();
      await expect(page.locator('.footer')).toBeVisible();
    });
  }

  test('reduced motion is honoured', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/demo.html');
    await openPanel(page);

    const durations = await page.evaluate(() => {
      const host = document.querySelector('div[data-aura-widget]') as HTMLElement;
      const nodes = Array.from(host.shadowRoot!.querySelectorAll('*'));
      return nodes.map((n) => getComputedStyle(n).animationDuration);
    });

    // Nothing animates for longer than a frame when the user asked for calm.
    for (const duration of durations) {
      expect(['0s', '0.01s']).toContain(duration);
    }
  });
});
