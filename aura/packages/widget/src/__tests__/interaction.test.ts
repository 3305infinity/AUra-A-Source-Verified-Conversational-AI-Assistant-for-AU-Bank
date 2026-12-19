/**
 * Keyboard, accessibility, error states and session handling.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuraWidget } from '../index';
import { API, WIDGET_ID, config, mockApi, settle, shadow } from './fixtures';

let api: ReturnType<typeof mockApi>;

function submit(root: ShadowRoot, question: string): void {
  const input = root.querySelector('textarea') as HTMLTextAreaElement;
  input.value = question;
  root.querySelector('form')!.dispatchEvent(
    new Event('submit', { bubbles: true, cancelable: true }),
  );
}

beforeEach(() => {
  api = mockApi();
});

afterEach(() => {
  AuraWidget.destroyAll();
  api.restore();
  document.body.replaceChildren();
});

describe('opening and closing', () => {
  it('the launcher toggles the panel and reports its state', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();
    const root = shadow();
    const launcher = root.querySelector('.launcher') as HTMLButtonElement;

    expect(launcher.getAttribute('aria-expanded')).toBe('false');
    launcher.click();
    expect(root.querySelector('.panel')).not.toBeNull();
    expect(launcher.getAttribute('aria-expanded')).toBe('true');

    launcher.click();
    expect(root.querySelector('.panel')).toBeNull();
    expect(launcher.getAttribute('aria-expanded')).toBe('false');
  });

  it('focus lands in the input when the panel opens', async () => {
    // Saves a keystroke for everyone and a whole navigation for a
    // screen-reader user.
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();
    const root = shadow();
    (root.querySelector('.launcher') as HTMLButtonElement).click();

    expect(root.activeElement).toBe(root.querySelector('textarea'));
  });

  it('focus returns to the launcher when the panel closes', async () => {
    // Leaving focus on a removed node drops a keyboard user at the top of
    // the host page.
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();
    const root = shadow();
    const launcher = root.querySelector('.launcher') as HTMLButtonElement;

    launcher.click();
    launcher.click();

    expect(root.activeElement).toBe(launcher);
  });

  it('Escape closes the panel', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    root
      .querySelector('.panel')!
      .dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

    expect(root.querySelector('.panel')).toBeNull();
  });

  it('is not a keyboard trap: no aria-modal, no focus containment', async () => {
    // The widget floats over a page the user may still want to read. A
    // dialog that will not let you tab back to the host page is a trap.
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();

    const panel = shadow().querySelector('.panel')!;
    expect(panel.getAttribute('role')).toBe('dialog');
    expect(panel.hasAttribute('aria-modal')).toBe(false);
  });
});

describe('accessibility', () => {
  it('the panel, input and close button are all labelled', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    expect(root.querySelector('.panel')!.getAttribute('aria-label')).toBeTruthy();
    expect(root.querySelector('textarea')!.getAttribute('aria-label')).toBeTruthy();
    expect(root.querySelector('.header__close')!.getAttribute('aria-label')).toBeTruthy();
    expect(root.querySelector('.header__select')!.getAttribute('aria-label')).toBeTruthy();
  });

  it('a polite live region exists before any message arrives', async () => {
    // A region inserted at the same moment its contents change is not
    // announced: it has to already be in the accessibility tree.
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();

    const live = shadow().querySelector('[aria-live]')!;
    expect(live.getAttribute('aria-live')).toBe('polite');
    expect(live.getAttribute('role')).toBe('status');
  });

  it('a new reply is announced', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    submit(root, 'What is the annual fee?');
    await settle(14);

    expect(root.querySelector('[aria-live]')!.textContent).toContain('New reply');
    expect(root.querySelector('[aria-live]')!.textContent).toContain('199 rupees');
  });

  it('the log is marked as a log', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    expect(shadow().querySelector('.log')!.getAttribute('role')).toBe('log');
  });

  it('the answer carries the language it was written in', async () => {
    // A screen reader reading Hindi with an English voice is unintelligible.
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    submit(root, 'What is the annual fee?');
    await settle(14);

    const bubbles = root.querySelectorAll('.msg--assistant');
    expect(bubbles[bubbles.length - 1].getAttribute('lang')).toBe('en');
  });
});

describe('the composer', () => {
  it('Enter sends and Shift+Enter does not', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();
    const input = root.querySelector('textarea') as HTMLTextAreaElement;

    input.value = 'What is the annual fee?';
    input.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true }),
    );
    await settle(4);
    expect(api.calls.some((c) => c.includes('/messages'))).toBe(false);

    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await settle(14);
    expect(api.calls.some((c) => c.includes('/messages'))).toBe(true);
  });

  it('an empty question is not sent', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    submit(root, '   ');
    await settle(6);

    expect(api.calls.some((c) => c.includes('/messages'))).toBe(false);
  });

  it('the input is disabled while a question is in flight', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();
    const input = root.querySelector('textarea') as HTMLTextAreaElement;

    submit(root, 'What is the annual fee?');
    expect(input.disabled).toBe(true);

    await settle(14);
    expect(input.disabled).toBe(false);
  });

  it('shows a thinking indicator and then removes it', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    submit(root, 'What is the annual fee?');
    expect(root.querySelector('.status')).not.toBeNull();

    await settle(14);
    expect(root.querySelector('.status')).toBeNull();
  });

  it('caps the input at the length the server accepts', async () => {
    // Turns a 422 into a key that simply does not type.
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    expect((shadow().querySelector('textarea') as HTMLTextAreaElement).maxLength).toBe(512);
  });

  it('a suggested question asks it and removes the suggestions', async () => {
    api.restore();
    api = mockApi({
      configBody: config({ suggested_questions: ['What is the annual fee?', 'Minimum balance?'] }),
    });

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    expect(root.querySelectorAll('.suggestions button')).toHaveLength(2);
    (root.querySelector('.suggestions button') as HTMLButtonElement).click();
    await settle(14);

    expect(root.querySelector('.suggestions')).toBeNull();
    expect(api.calls.some((c) => c.includes('/messages'))).toBe(true);
  });
});

describe('errors', () => {
  it('a server failure shows a retry button that works', async () => {
    api.restore();
    api = mockApi({ fail: { '/messages': 500 } });

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    submit(root, 'What is the annual fee?');
    await settle(14);

    const error = root.querySelector('.error')!;
    expect(error.textContent).toContain('temporarily unavailable');

    api.restore();
    api = mockApi();
    (error.querySelector('button') as HTMLButtonElement).click();
    await settle(16);

    expect(root.querySelector('.error')).toBeNull();
    expect(root.querySelector('.claim__text')).not.toBeNull();
  });

  it('a rate limit shows the wait and offers no retry button', async () => {
    // Retrying into a limiter is how a client turns one refusal into a loop.
    api.restore();
    api = mockApi({ fail: { '/messages': 429 } });

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    submit(root, 'What is the annual fee?');
    await settle(14);

    const error = root.querySelector('.error')!;
    expect(error.textContent).toContain('Too many questions');
    expect(error.textContent).toContain('7s');
    expect(error.querySelector('button')).toBeNull();
  });

  it('a blocked request does not claim the user is offline', async () => {
    // CORS, CSP and a dead network are indistinguishable to `fetch`, so the
    // message must not send an integrator looking in the wrong place.
    const original = globalThis.fetch;
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      const url = input.toString();
      if (url.endsWith('/config')) return original(input as never);
      throw new TypeError('Failed to fetch');
    }) as typeof fetch;

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    submit(root, 'What is the annual fee?');
    await settle(14);

    expect(root.querySelector('.error')!.textContent).toContain('blocking the request');
    globalThis.fetch = original;
  });

  it('reports every handled error to the host page', async () => {
    api.restore();
    api = mockApi({ fail: { '/messages': 500 } });
    const onError = vi.fn();

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true, onError });
    await settle();

    submit(shadow(), 'What is the annual fee?');
    await settle(14);

    expect(onError).toHaveBeenCalled();
  });

  it('an answer that arrives after destroy touches nothing', async () => {
    const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();

    submit(shadow(), 'What is the annual fee?');
    widget.destroy();
    await settle(16);

    expect(document.querySelector('[data-aura-widget]')).toBeNull();
  });
});

describe('sessions', () => {
  it('opens a session lazily, not on page load', async () => {
    // A page view with no interaction must cost a config fetch and nothing
    // else: no session, no synthetic tenant, no conversation row.
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();

    expect(api.calls.filter((c) => c.endsWith('/config'))).toHaveLength(1);
    expect(api.calls.filter((c) => c.endsWith('/session'))).toHaveLength(0);
  });

  it('reuses one session and one conversation across turns', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    submit(root, 'First question?');
    await settle(14);
    submit(root, 'Second question?');
    await settle(14);

    expect(api.calls.filter((c) => c.endsWith('/session'))).toHaveLength(1);
    expect(api.calls.filter((c) => c.endsWith('/conversations'))).toHaveLength(1);
    expect(api.calls.filter((c) => c.includes('/messages'))).toHaveLength(2);
  });

  it('re-opens a session once after a 401 and retries', async () => {
    // A suspended laptop or a rotated key produces an expiry the clock did
    // not predict. The user must not see it.
    const original = globalThis.fetch;
    let messageAttempts = 0;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = input.toString();
      if (url.includes('/messages')) {
        messageAttempts += 1;
        if (messageAttempts === 1) {
          return new Response(
            JSON.stringify({ error: { code: 'auth_expired_token', message: 'gone' } }),
            { status: 401, headers: { 'Content-Type': 'application/json' } },
          );
        }
      }
      return original(input as never, init);
    }) as typeof fetch;

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    submit(root, 'What is the annual fee?');
    await settle(20);

    expect(messageAttempts).toBe(2);
    expect(root.querySelector('.claim__text')).not.toBeNull();
    expect(root.querySelector('.error')).toBeNull();
    globalThis.fetch = original;
  });

  it('sends feedback and marks the button pressed', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    const root = shadow();

    submit(root, 'What is the annual fee?');
    await settle(14);

    const helpful = root.querySelector('.feedback button') as HTMLButtonElement;
    helpful.click();
    await settle(12);

    expect(helpful.getAttribute('aria-pressed')).toBe('true');
    expect(root.querySelector('.feedback__note')!.textContent).toContain('Thank you');
    expect(api.calls.some((c) => c.startsWith('PUT') && c.includes('/feedback'))).toBe(true);
  });

  it('never attaches cookies to an API request', async () => {
    // The server's CORS policy refuses credentialed cross-origin requests;
    // asking for them would break the widget on every customer domain.
    const seen: RequestInit[] = [];
    const original = globalThis.fetch;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init) seen.push(init);
      return original(input as never, init);
    }) as typeof fetch;

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();
    submit(shadow(), 'What is the annual fee?');
    await settle(14);

    expect(seen.length).toBeGreaterThan(0);
    for (const init of seen) expect(init.credentials).toBe('omit');
    globalThis.fetch = original;
  });
});

describe('the language sent on the wire', () => {
  /**
   * The spelling the API accepts is `hi-latn`. The widget used to re-spell it
   * as `hi_latn` on the way out, so every Hinglish question came back a 422
   * -- in the browser, against the real backend. These tests did not catch it
   * because the fake accepted both. The fake now rejects what the server
   * rejects, which is what makes these assertions worth anything.
   */
  it('sends Hinglish in the spelling the API accepts', async () => {
    const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();

    expect(widget.setLanguage('hi-latn')).toBe(true);
    submit(shadow(), 'Debit card ki annual fees kya hai?');
    await settle(12);

    const asked = api.requests.find((request) => request.url.includes('/messages'));
    expect(asked?.body.language).toBe('hi-latn');
    // A 422 would have rendered an error instead of an answer.
    expect(shadow().querySelector('.error')).toBeNull();
  });

  it('refuses the underscore spelling in configuration, by name', () => {
    // Configuration is validated strictly rather than silently corrected: a
    // host page that writes `hi_latn` has a typo, and telling them which
    // values exist is more use than quietly answering in English.
    expect(() =>
      AuraWidget.init({
        widgetId: WIDGET_ID,
        apiBaseUrl: API,
        language: 'hi_latn' as never,
      }),
    ).toThrow(/hi-latn/);
  });

  it('ignores a runtime switch to a language the tenant did not enable', async () => {
    const widget = AuraWidget.init({
      widgetId: WIDGET_ID,
      apiBaseUrl: API,
      startOpen: true,
    });
    await settle();

    expect(widget.setLanguage('ta' as never)).toBe(false);

    submit(shadow(), 'question');
    await settle(12);

    const asked = api.requests.find((request) => request.url.includes('/messages'));
    expect(asked?.body.language).toBe('en');
  });

  it('sends Hindi and English unchanged', async () => {
    for (const language of ['hi', 'en'] as const) {
      const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
      await settle();
      widget.setLanguage(language);
      submit(shadow(), 'question');
      await settle(12);

      const asked = api.requests.filter((request) => request.url.includes('/messages')).pop();
      expect(asked?.body.language).toBe(language);
      widget.destroy();
    }
  });
});
