/**
 * What reaches the page, and what cannot.
 *
 * The XSS tests here matter more than they look. Answer text is quoted
 * **verbatim** from crawled banking documents — third-party HTML that the
 * ingestion pipeline treats as untrusted — so a payload sitting in a fee
 * schedule arrives in a claim unchanged. These are the tests that say it
 * arrives as characters rather than as markup.
 */

import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { AuraWidget } from '../index';
import { safeImageUrl, safeLinkUrl } from '../config';
import { API, WIDGET_ID, answer, config, mockApi, settle, shadow } from './fixtures';

let api: ReturnType<typeof mockApi>;

/** The newest assistant bubble.
 *
 * The welcome message is an assistant bubble too, and it is first in the
 * log, so a plain `.msg--assistant` query always finds that instead of the
 * answer under test.
 */
function lastAnswer(root: ShadowRoot): Element {
  const all = root.querySelectorAll('.msg--assistant');
  return all[all.length - 1];
}

async function ask(question = 'What is the annual fee?'): Promise<ShadowRoot> {
  const widget = AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
  await settle();
  const root = shadow();
  const input = root.querySelector('textarea') as HTMLTextAreaElement;
  input.value = question;
  root.querySelector('form')!.dispatchEvent(
    new Event('submit', { bubbles: true, cancelable: true }),
  );
  await settle(14);
  expect(widget.isOpen).toBe(true);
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

describe('a grounded answer', () => {
  it('renders the claim and its citation as a real link', async () => {
    const root = await ask();

    const text = root.querySelector('.claim__text')!.textContent;
    expect(text).toContain('199 rupees');

    const anchor = root.querySelector('.cite a') as HTMLAnchorElement;
    expect(anchor.href).toBe('https://www.aubank.in/charges');
    expect(anchor.target).toBe('_blank');
    expect(anchor.rel).toBe('noopener noreferrer');
    expect(anchor.textContent).toContain('Debit card charges');

    // The section title and the effective date are rendered beside the link
    // rather than inside it, so the clickable text stays the document and its
    // page. This assertion moved off the anchor and onto the citation when
    // that changed; what it checks -- that neither is dropped -- has not.
    const cite = root.querySelector('.cite')!;
    expect(cite.textContent).toContain('Annual fees');
    expect(cite.textContent).toContain('2026-04-01');
  });

  it('tells a screen reader the link leaves the page', async () => {
    const root = await ask();
    expect(root.querySelector('.cite a .sr')!.textContent).toContain('opens in a new tab');
  });

  it('shows the feedback controls once an answer exists', async () => {
    const root = await ask();
    const buttons = root.querySelectorAll('.feedback button');
    expect(buttons).toHaveLength(2);
    expect(buttons[0].getAttribute('aria-pressed')).toBe('false');
  });
});

describe('abstention, conflicts and limitations', () => {
  it('renders an abstention as prose with no claims', async () => {
    api.restore();
    api = mockApi({
      assistant: answer({
        status: 'insufficient_evidence',
        message: 'No indexed document covers this question.',
        answer: {
          state: 'insufficient_evidence',
          text: 'No indexed document covers this question.',
          language: 'en',
          claims: [],
          conflicts: [],
          unanswered_aspects: [],
          limitations: [],
        },
      }),
    });

    const root = await ask();

    expect(lastAnswer(root).textContent).toContain(
      'No indexed document covers this question',
    );
    expect(root.querySelector('.claims')).toBeNull();
  });

  it('says a quote continues in the source without finishing it', async () => {
    // The sentence spanned a chunk boundary, so only this much was
    // retrieved. The widget is embedded on third-party pages; a completed
    // sentence here would be invented bank wording published under a
    // citation on somebody else's site.
    const severed = 'Eligibility for an Everyday Savings account requires the applicant to';
    api.restore();
    api = mockApi({
      assistant: answer({
        answer: {
          state: 'answered',
          text: severed,
          language: 'en',
          claims: [
            {
              text: severed,
              citations: [],
              aspect: null,
              verbatim: true,
              continues_in_source: true,
            },
          ],
          conflicts: [],
          unanswered_aspects: [],
          limitations: [],
        },
      }),
    });

    const root = await ask();

    const claim = root.querySelector('.claim__text');
    expect(claim?.textContent).toContain(severed);
    expect(root.querySelector('.claim__continues')).not.toBeNull();
    // The quoted words are untouched; only the marker was appended.
    expect(claim?.textContent).toBe(`${severed} […continues in the source]`);
  });

  it('says a quote started earlier without supplying its opening', async () => {
    // The back half of "Example Bank waives…", with the head left in the
    // previous chunk. Same rule as the tail: mark it, never fill it in.
    const headless = 'nk waives the annual maintenance charge for holders aged 60.';
    api.restore();
    api = mockApi({
      assistant: answer({
        answer: {
          state: 'answered',
          text: headless,
          language: 'en',
          claims: [
            {
              text: headless,
              citations: [],
              aspect: null,
              verbatim: true,
              continues_from_source: true,
            },
          ],
          conflicts: [],
          unanswered_aspects: [],
          limitations: [],
        },
      }),
    });

    const root = await ask();

    const claim = root.querySelector('.claim__text');
    expect(root.querySelector('.claim__continues')).not.toBeNull();
    expect(claim?.textContent).toBe(`[the source sentence starts earlier…] ${headless}`);
  });

  it('shows no continuation marker on a complete sentence', async () => {
    api.restore();
    api = mockApi({
      assistant: answer({
        answer: {
          state: 'answered',
          text: 'The annual fee is 199 rupees.',
          language: 'en',
          claims: [
            {
              text: 'The annual fee is 199 rupees.',
              citations: [],
              aspect: null,
              verbatim: true,
            },
          ],
          conflicts: [],
          unanswered_aspects: [],
          limitations: [],
        },
      }),
    });

    const root = await ask();

    expect(root.querySelector('.claim__continues')).toBeNull();
  });

  it('shows a conflict warning when sources disagree', async () => {
    api.restore();
    api = mockApi({
      assistant: answer({
        answer: {
          state: 'conflicting_evidence',
          text: 'Two sources give different figures.',
          language: 'en',
          claims: [],
          unanswered_aspects: [],
          limitations: [],
          conflicts: [
            {
              subject: 'annual fee',
              explanation: 'One document says 199 and another says 299.',
              date_separated: false,
              claims: [
                { text: 'The fee is 199.', citations: [], aspect: null, verbatim: true },
                { text: 'The fee is 299.', citations: [], aspect: null, verbatim: true },
              ],
            },
          ],
        },
      }),
    });

    const root = await ask();
    const block = root.querySelector('.block--conflict')!;
    expect(block.textContent).toContain('Sources disagree');
    expect(block.textContent).toContain('199');
    expect(block.textContent).toContain('299');
  });

  it('renders unanswered aspects and limitations separately', async () => {
    api.restore();
    api = mockApi({
      assistant: answer({
        answer: {
          state: 'partial',
          text: 'Partly answered.',
          language: 'en',
          claims: [],
          conflicts: [],
          unanswered_aspects: ['current account minimum balance'],
          limitations: ['Figures are from the April 2026 schedule.'],
        },
      }),
    });

    const root = await ask();
    const headings = Array.from(root.querySelectorAll('.block__heading')).map(
      (node) => node.textContent,
    );
    expect(headings).toContain('Not established');
    expect(headings).toContain('Worth knowing');
  });

  it('adds the no-account-access line to a handoff', async () => {
    api.restore();
    api = mockApi({
      assistant: answer({
        intent: 'account_handoff',
        status: 'refused',
        message: 'AUra cannot look up your account.',
        answer: null,
      }),
    });

    const root = await ask('What is my balance?');
    expect(lastAnswer(root).textContent).toContain(
      'cannot see your account',
    );
  });

  it('renders a missing comparison cell as a dash, never by omitting it', async () => {
    // Dropping an empty cell shifts every value one product left, which is
    // how a comparison table states a fee for the wrong product.
    api.restore();
    api = mockApi({
      assistant: answer({
        comparison: [
          {
            attribute: 'Minimum balance',
            values: [
              { product: 'Savings', value: '5,000' },
              { product: 'Current', value: null },
            ],
          },
        ],
      }),
    });

    const root = await ask();
    const cells = Array.from(root.querySelectorAll('tbody td')).map((n) => n.textContent);
    expect(cells).toEqual(['5,000', '\u2014']);
  });
});

describe('injected content stays inert', () => {
  it('markup inside an answer is rendered as text', async () => {
    const payload = '<img src=x onerror="window.__aura_xss = true">';
    api.restore();
    api = mockApi({
      assistant: answer({
        message: `The fee is 199. ${payload}`,
        answer: {
          state: 'answered',
          text: 'x',
          language: 'en',
          conflicts: [],
          unanswered_aspects: [],
          limitations: [],
          claims: [{ text: payload, citations: [], aspect: null, verbatim: true }],
        },
      }),
    });

    const root = await ask();

    expect((window as unknown as Record<string, unknown>).__aura_xss).toBeUndefined();
    expect(root.querySelector('img')).toBeNull();
    expect(root.querySelector('.claim__text')!.textContent).toBe(payload);
  });

  it('a javascript: citation URL is rendered as plain text, not a link', async () => {
    api.restore();
    api = mockApi({
      assistant: answer({
        answer: {
          state: 'answered',
          text: 'x',
          language: 'en',
          conflicts: [],
          unanswered_aspects: [],
          limitations: [],
          claims: [
            {
              text: 'The fee is 199.',
              aspect: null,
              verbatim: true,
              citations: [
                {
                  document_title: 'Charges',
                  source_url: 'javascript:alert(1)',
                  section_title: null,
                  page_number: null,
                  effective_date: null,
                },
              ],
            },
          ],
        },
      }),
    });

    const root = await ask();
    expect(root.querySelector('.cite a')).toBeNull();
    expect(root.querySelector('.cite')!.textContent).toContain('Charges');
  });

  it('a javascript: official URL is not linked', async () => {
    api.restore();
    api = mockApi({ assistant: answer({ official_urls: ['javascript:alert(1)'] }) });

    const root = await ask();
    const anchors = Array.from(root.querySelectorAll('a')).map((a) => a.href);
    expect(anchors.some((href) => href.startsWith('javascript:'))).toBe(false);
  });

  it('markup in a configured welcome message stays text', async () => {
    api.restore();
    api = mockApi({
      configBody: config({ welcome_message: '<script>window.__aura_cfg=1</script>' }),
    });

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();

    expect((window as unknown as Record<string, unknown>).__aura_cfg).toBeUndefined();
    expect(shadow().querySelector('script')).toBeNull();
    expect(shadow().querySelector('.msg__text')!.textContent).toContain('<script>');
  });

  it('a non-https logo URL is dropped rather than rendered', async () => {
    api.restore();
    api = mockApi({
      configBody: config({ logo_url: 'data:image/svg+xml,<svg onload=alert(1)>' }),
    });

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API, startOpen: true });
    await settle();

    expect(shadow().querySelector('.header__logo')).toBeNull();
  });

  it('a malformed accent colour cannot close the CSS declaration', async () => {
    api.restore();
    api = mockApi({ configBody: config({ accent_colour: '#000; } body { display: none } .x {' }) });

    AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
    await settle();

    const css = shadow().querySelector('style')!.textContent!;
    expect(css).not.toContain('body { display: none }');
    // Fell back to the default rather than trusting the value.
    expect(css).toContain('--aura-accent: #6d28d9');
  });
});

describe('URL guards', () => {
  it.each([
    'javascript:alert(1)',
    'data:text/html,<script>alert(1)</script>',
    'vbscript:msgbox(1)',
    'not a url',
    '',
  ])('safeLinkUrl rejects %s', (value) => {
    expect(safeLinkUrl(value)).toBeNull();
  });

  it('safeLinkUrl allows http and https', () => {
    expect(safeLinkUrl('https://www.aubank.in/x')).toBe('https://www.aubank.in/x');
    expect(safeLinkUrl('http://localhost:8000/x')).toBe('http://localhost:8000/x');
  });

  it('safeImageUrl allows only https', () => {
    expect(safeImageUrl('https://cdn.example/logo.png')).toBe('https://cdn.example/logo.png');
    expect(safeImageUrl('http://cdn.example/logo.png')).toBeNull();
    expect(safeImageUrl('data:image/svg+xml,<svg/>')).toBeNull();
  });
});
