/**
 * The conversation must survive the panel being rebuilt.
 *
 * The panel is thrown away and recreated on every open, and again on every
 * language change, because `setLanguage` repaints the chrome by closing and
 * reopening. That rebuild used to take the turns with it, which users met as
 * two apparently separate bugs: closing and reopening showed an empty
 * conversation, and switching language stripped the feedback buttons off
 * answers already on screen so they could no longer be rated.
 *
 * They were one bug. These tests pin the fix from both directions, and pin the
 * two things the fix must not break: no second conversation may be started,
 * and no turn may be duplicated.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuraWidget } from '../index';
import { API, WIDGET_ID, config, mockApi, settle, shadow } from './fixtures';

let api: ReturnType<typeof mockApi>;

function submit(root: ShadowRoot, question: string): void {
  const input = root.querySelector('textarea') as HTMLTextAreaElement;
  input.value = question;
  root.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
}

function openPanel(root: ShadowRoot): void {
  (root.querySelector('.launcher') as HTMLButtonElement).click();
}

function closePanel(root: ShadowRoot): void {
  (root.querySelector('.header__close') as HTMLButtonElement).click();
}

function chooseLanguage(root: ShadowRoot, language: string): void {
  const select = root.querySelector('.header__select') as HTMLSelectElement;
  select.value = language;
  select.dispatchEvent(new Event('change', { bubbles: true }));
}

/** Turns only. The welcome block is panel chrome and lives outside these. */
function turns(root: ShadowRoot): number {
  return root.querySelectorAll('.transcript .msg').length;
}

function transcriptText(root: ShadowRoot): string {
  return root.querySelector('.transcript')?.textContent ?? '';
}

function countCalls(method: string, ending: RegExp): number {
  return api.calls.filter((call) => {
    const [verb, url] = call.split(' ');
    return verb === method && ending.test(url);
  }).length;
}

/**
 * Hold the answer open. Wraps whatever `mockApi` installed rather than
 * replacing it, so the routing and the recorded calls stay the real ones.
 */
function holdAnswers(): () => void {
  const inner = globalThis.fetch;
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).includes('/messages')) await gate;
    return inner(input, init);
  }) as typeof fetch;
  return release;
}

async function ask(root: ShadowRoot, question = 'What is the annual fee?'): Promise<void> {
  submit(root, question);
  await settle();
}

/** An initialised widget with its panel already open. */
async function start(): Promise<ShadowRoot> {
  AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
  await settle();
  const root = shadow();
  openPanel(root);
  return root;
}

beforeEach(() => {
  api = mockApi();
});

afterEach(() => {
  AuraWidget.destroyAll();
  api.restore();
  document.body.replaceChildren();
});

describe('transcript restoration', () => {
  it('keeps the conversation visible after closing and reopening', async () => {
    const root = await start();
    await ask(root);

    const before = turns(root);
    expect(before).toBe(2); // the question and its answer
    expect(transcriptText(root)).toContain('annual fee');

    closePanel(root);
    expect(root.querySelector('.panel')).toBeNull();

    openPanel(root);
    expect(turns(root)).toBe(before);
    expect(transcriptText(root)).toContain('annual fee');
  });

  it('does not duplicate turns when the panel is reopened repeatedly', async () => {
    const root = await start();
    await ask(root);
    const before = turns(root);

    for (let i = 0; i < 3; i += 1) {
      closePanel(root);
      openPanel(root);
    }

    expect(turns(root)).toBe(before);
  });

  it('does not start a second conversation when the panel is reopened', async () => {
    const root = await start();
    await ask(root);

    closePanel(root);
    openPanel(root);
    await ask(root, 'And the replacement fee?');

    expect(countCalls('POST', /\/conversations$/)).toBe(1);
    expect(turns(root)).toBe(4);
  });

  it('shows the welcome message once, not once per reopen', async () => {
    const root = await start();
    closePanel(root);
    openPanel(root);

    // The welcome lives in the panel, which is rebuilt; the transcript holds
    // only turns. One welcome is the correct count after a reopen, and the
    // direct-child selector means a restored answer cannot be mistaken for it.
    expect(root.querySelectorAll('.log > .msg--assistant')).toHaveLength(1);
  });

  it('starts with an empty transcript', async () => {
    const root = await start();
    const transcript = root.querySelector('.transcript');
    expect(transcript).not.toBeNull();
    expect(transcript!.children).toHaveLength(0);
  });

  it('reopens on the newest turn rather than at the welcome message', async () => {
    // jsdom does no layout, so every element reports a scrollHeight of 0 and
    // "scrolled to the bottom" would be true of any widget at all. Give the
    // elements a height so the assertion can fail.
    Object.defineProperty(HTMLElement.prototype, 'scrollHeight', {
      configurable: true,
      get: () => 500,
    });
    try {
      const root = await start();
      await ask(root);

      closePanel(root);
      openPanel(root);

      // A restored conversation that opens scrolled to the top looks exactly
      // like one that was lost: the user's own question with no answer under it.
      expect((root.querySelector('.log') as HTMLElement).scrollTop).toBe(500);
    } finally {
      delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight;
    }
  });

  it('gives a widget initialised again after destroy a clean transcript', async () => {
    const root = await start();
    await ask(root);
    expect(turns(root)).toBe(2);

    AuraWidget.destroyAll();
    document.body.replaceChildren();

    const second = await start();
    // A new instance is a new visitor: nothing of the old one may leak in.
    expect(turns(second)).toBe(0);
    expect(transcriptText(second)).not.toContain('annual fee');
  });
});

describe('feedback controls across a language change', () => {
  it('leaves the feedback buttons on an answered turn', async () => {
    const root = await start();
    await ask(root);

    const before = root.querySelectorAll('.feedback button').length;
    expect(before).toBeGreaterThan(0);

    chooseLanguage(root, 'hi');

    expect(root.querySelectorAll('.feedback button')).toHaveLength(before);
  });

  it('keeps those buttons working rather than merely present', async () => {
    const root = await start();
    await ask(root);

    chooseLanguage(root, 'hi');

    // Re-attaching a detached node keeps its listeners; re-rendering it would
    // not. This is the assertion that tells those two cases apart -- a rebuilt
    // button would still be present and still be counted, but would be inert.
    (root.querySelector('.feedback button') as HTMLButtonElement).click();
    await settle();

    expect(countCalls('PUT', /\/feedback$/)).toBe(1);
  });

  it('keeps the answer in the language it was answered in', async () => {
    const root = await start();
    await ask(root);

    chooseLanguage(root, 'hi');

    // The chrome is Hindi now; the English answer stays English. A Hindi
    // answer does not become an English one because the picker moved.
    expect(transcriptText(root)).toContain('annual fee');
    expect(turns(root)).toBe(2);
  });

  it('does not start a second conversation on a language change', async () => {
    const root = await start();
    await ask(root);
    chooseLanguage(root, 'hi');
    await ask(root, 'वार्षिक शुल्क क्या है?');

    expect(countCalls('POST', /\/conversations$/)).toBe(1);
  });

  it('survives switching language and then reopening', async () => {
    const root = await start();
    await ask(root);
    const before = turns(root);

    chooseLanguage(root, 'hi');
    closePanel(root);
    openPanel(root);

    expect(turns(root)).toBe(before);
    expect(root.querySelectorAll('.feedback button').length).toBeGreaterThan(0);
  });
});

describe('a question closed on mid-answer', () => {
  it('still has its answer waiting when the panel is reopened', async () => {
    const root = await start();
    const release = holdAnswers();
    submit(root, 'What is the annual fee?');
    await settle();

    // The user gives up waiting and closes the panel.
    closePanel(root);
    release();
    await settle();

    openPanel(root);
    expect(transcriptText(root)).toContain('annual fee');
    expect(turns(root)).toBe(2);
  });
});

describe('a slow first answer explains itself', () => {
  beforeEach(() => {
    // Real time still advances the fake clock, so the widget's own async start
    // settles normally and only the long wait has to be fast-forwarded.
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('says so once the wait is long enough to worry about', async () => {
    const root = await start();
    const release = holdAnswers();
    submit(root, 'What is the annual fee?');
    await settle();

    const status = root.querySelector('.status') as HTMLElement;
    expect(status).not.toBeNull();
    expect(status.textContent).toContain('Looking through the documents');

    await vi.advanceTimersByTimeAsync(8_000);
    expect(status.textContent).toMatch(/Still looking/);
    // What the user is told changed. How long the request is given did not:
    // this is a `setTimeout` beside the request, not a timeout on it, so the
    // pending answer is still pending and still welcome.
    expect(status.isConnected).toBe(true);

    release();
    await settle();
    expect(root.querySelector('.status')).toBeNull();
    expect(transcriptText(root)).toContain('annual fee');
  });

  it('says it in the language the panel is in', async () => {
    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, language: 'hi' });
    await settle();
    const root = shadow();
    openPanel(root);

    const release = holdAnswers();
    submit(root, 'वार्षिक शुल्क क्या है?');
    await settle();

    await vi.advanceTimersByTimeAsync(8_000);
    expect((root.querySelector('.status') as HTMLElement).textContent).toContain(
      'अभी भी देखा जा रहा है',
    );

    release();
    await settle();
  });

  it('says nothing extra when the answer arrives promptly', async () => {
    const root = await start();
    await ask(root);

    await vi.advanceTimersByTimeAsync(20_000);
    expect(transcriptText(root)).not.toMatch(/Still looking/);
  });

  it('does not fire into a destroyed widget', async () => {
    const root = await start();
    const release = holdAnswers();
    submit(root, 'What is the annual fee?');
    await settle();

    AuraWidget.destroyAll();
    await vi.advanceTimersByTimeAsync(8_000);

    // The point is that the timer firing after destroy neither throws nor
    // resurrects any node.
    expect(document.querySelector('[data-aura-widget]')).toBeNull();

    release();
    await settle();
  });
});

describe('the transcript under a suggested-question panel', () => {
  it('sits below the suggestions and keeps them out of the turn count', async () => {
    api.restore();
    api = mockApi({
      configBody: config({ suggested_questions: ['What is the annual fee?'] }),
    });

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();
    const root = shadow();
    openPanel(root);

    expect(root.querySelectorAll('.suggestions button')).toHaveLength(1);
    expect(turns(root)).toBe(0);

    (root.querySelector('.suggestions button') as HTMLButtonElement).click();
    await settle();

    expect(turns(root)).toBe(2);

    closePanel(root);
    openPanel(root);
    expect(turns(root)).toBe(2);
    expect(root.querySelectorAll('.suggestions button')).toHaveLength(1);
  });
});
