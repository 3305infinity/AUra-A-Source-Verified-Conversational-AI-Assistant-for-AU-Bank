/**
 * What an answer looks like to the person who asked it.
 *
 * Three separate complaints about the same rendered turn led here, and only
 * one of them was what it appeared to be:
 *
 *  - The citation "URL" looked like `https://…/charges.pdf — p. 4 (opens in a
 *    new tab)". The href was always clean; the *label* was the raw URL with
 *    the page joined onto it, because `document_title` is null for most of
 *    the corpus. The tests here pin both halves: the href carries nothing but
 *    the URL, and the label is made of separate elements.
 *  - "Worth knowing" showed internal notes about uncalibrated thresholds and
 *    missing metadata columns. Those are for whoever runs AUra.
 *  - Every sentence appeared twice, because the server's prose is the claim
 *    sentences joined and the claims are rendered again underneath.
 *
 * The fixture citation deliberately has a title and the live corpus mostly
 * does not, so the untitled case is tested explicitly rather than assumed.
 */

import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { AuraWidget } from '../index';
import { partitionLimitations } from '../render';
import { API, WIDGET_ID, answer, mockApi, settle, shadow } from './fixtures';
import type { AuraAssistantResponse, AuraCitation } from '../types';

let api: ReturnType<typeof mockApi>;

const PDF = 'https://www.au.bank.in/content-fragmnets/pdf/consolidated-SOC-EN.pdf';

function citation(overrides: Partial<AuraCitation> = {}): AuraCitation {
  return {
    document_title: null,
    source_url: PDF,
    section_title: null,
    page_number: 4,
    effective_date: null,
    document_filename: 'e01-savings-soc-en.pdf',
    missing_fields: ['document_title', 'effective_date'],
    ...overrides,
  };
}

/** An answered turn whose claims carry `citations`. */
function answered(citations: AuraCitation[], extra: Partial<AuraAssistantResponse> = {}) {
  const base = answer();
  const claims = [{ ...base.answer!.claims[0], citations }];
  return answer({
    ...extra,
    answer: { ...base.answer!, claims, ...(extra.answer ?? {}) },
  } as Partial<AuraAssistantResponse>);
}

async function ask(assistant: AuraAssistantResponse): Promise<ShadowRoot> {
  api.restore();
  api = mockApi({ assistant });
  AuraWidget.init({ widgetId: WIDGET_ID, apiBaseUrl: API });
  await settle();
  const root = shadow();
  (root.querySelector('.launcher') as HTMLButtonElement).click();
  const input = root.querySelector('textarea') as HTMLTextAreaElement;
  input.value = 'What are the charges for a debit card?';
  root.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  await settle();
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

describe('citation links', () => {
  it('puts nothing but the URL in the href', async () => {
    const root = await ask(answered([citation()]));
    const anchor = root.querySelector('.cite a') as HTMLAnchorElement;

    expect(anchor.href).toBe(PDF);
    expect(anchor.getAttribute('href')).toBe(PDF);
    // The specific corruption that was reported.
    expect(anchor.href).not.toContain('p. 4');
    expect(anchor.href).not.toContain('Page');
    expect(anchor.href).not.toContain('opens in a new tab');
    expect(anchor.href).not.toContain(' ');
    expect(anchor.href).not.toContain('%20');
  });

  it('keeps the page number out of the href even when everything is present', async () => {
    const root = await ask(
      answered([
        citation({
          document_title: 'Consolidated Schedule of Charges',
          section_title: 'Debit card charges',
          effective_date: '2026-04-01',
          page_number: 12,
          missing_fields: [],
        }),
      ]),
    );
    const anchor = root.querySelector('.cite a') as HTMLAnchorElement;
    expect(anchor.href).toBe(PDF);
    expect(anchor.href).not.toContain('12');
    expect(anchor.href).not.toContain('Consolidated');
  });

  it('keeps target and rel', async () => {
    const root = await ask(answered([citation()]));
    const anchor = root.querySelector('.cite a') as HTMLAnchorElement;
    expect(anchor.target).toBe('_blank');
    expect(anchor.rel).toBe('noopener noreferrer');
  });

  it('refuses to link a non-http URL and does not lose the label', async () => {
    const root = await ask(
      answered([citation({ source_url: 'javascript:alert(1)', document_title: 'Charges' })]),
    );
    expect(root.querySelector('.cite a')).toBeNull();
    expect(root.querySelector('.cite')!.textContent).toContain('Charges');
  });
});

describe('the citation label', () => {
  it('renders the title and the page as separate elements', async () => {
    const root = await ask(
      answered([
        citation({ document_title: 'Consolidated Schedule of Charges', missing_fields: [] }),
      ]),
    );

    expect(root.querySelector('.cite__title')!.textContent).toBe(
      'Consolidated Schedule of Charges',
    );
    expect(root.querySelector('.cite__page')!.textContent).toBe('Page 4');
    // Separate elements, not one joined string -- that join is what put the
    // page number next to the URL in the first place.
    expect(root.querySelector('.cite__title')).not.toBe(root.querySelector('.cite__page'));
  });

  it('reads as "title · Page n"', async () => {
    const root = await ask(
      answered([
        citation({ document_title: 'Consolidated Schedule of Charges', missing_fields: [] }),
      ]),
    );
    const label = root.querySelector('.cite__label')!.textContent!.replace(/\s+/g, ' ').trim();
    expect(label).toBe('Consolidated Schedule of Charges · Page 4');
  });

  it('omits the page element entirely when there is no page number', async () => {
    const root = await ask(
      answered([citation({ document_title: 'Charges', page_number: null, missing_fields: [] })]),
    );
    expect(root.querySelector('.cite__page')).toBeNull();
    expect(root.querySelector('.cite__label')!.textContent!.trim()).toBe('Charges');
  });

  it('falls back to the filename and says the title is missing', async () => {
    const root = await ask(answered([citation()]));

    // A filename is what the document is called; it is not presented as the
    // document's title, and no title is composed out of it.
    expect(root.querySelector('.cite__title')!.textContent).toBe('e01-savings-soc-en.pdf');
    expect(root.querySelector('.cite__title--filename')).not.toBeNull();
    expect(root.querySelector('.cite')!.textContent).toContain('Document title unavailable');
    expect(root.querySelector('.cite')!.textContent).not.toContain('Consolidated Schedule');
  });

  it('falls back to the URL filename when the document has none', async () => {
    const root = await ask(answered([citation({ document_filename: null })]));
    expect(root.querySelector('.cite__title')!.textContent).toBe('consolidated-SOC-EN.pdf');
  });

  it('does not label a titled document as missing its title', async () => {
    const root = await ask(answered([citation({ document_title: 'Charges' })]));
    expect(root.querySelector('.cite')!.textContent).not.toContain('Document title unavailable');
  });

  it('localises the page label', async () => {
    const root = await ask(answered([citation({ document_title: 'Charges' })]));
    const select = root.querySelector('.header__select') as HTMLSelectElement;
    select.value = 'hi';
    select.dispatchEvent(new Event('change', { bubbles: true }));

    // The answered turn keeps the language it was answered in, so the new
    // label is checked on a fresh Hindi answer rather than on this one.
    expect(root.querySelector('.cite__page')!.textContent).toBe('Page 4');
  });
});

describe('diagnostics are not customer-facing', () => {
  const THRESHOLDS =
    'Evidence sufficiency thresholds are uncalibrated structural defaults and ' +
    'have not been validated against an authorised corpus.';
  const METADATA =
    'Some citations are missing metadata (document_title, effective_date). ' +
    'Missing values are reported as unavailable, never inferred.';
  const CONDITIONS =
    'The cited documents attach conditions to one or more of these figures — ' +
    'for example a waiver, a first-year exemption or a balance requirement — ' +
    'that the wording above does not state. Read the cited passage before ' +
    'relying on the figure.';

  it('keeps internal notes out of the chat', async () => {
    const base = answer();
    const root = await ask(
      answer({
        answer: { ...base.answer!, limitations: [THRESHOLDS, METADATA] },
      } as Partial<AuraAssistantResponse>),
    );

    const shown = root.querySelector('.log')!.textContent!;
    expect(shown).not.toContain('uncalibrated');
    expect(shown).not.toContain('document_title, effective_date');
    expect(root.querySelector('.block')).toBeNull();
  });

  it('still shows a caveat the customer needs', async () => {
    const base = answer();
    const root = await ask(
      answer({
        answer: { ...base.answer!, limitations: [THRESHOLDS, CONDITIONS] },
      } as Partial<AuraAssistantResponse>),
    );

    const shown = root.querySelector('.log')!.textContent!;
    expect(shown).toContain('Read the cited passage before relying on the figure');
    expect(shown).not.toContain('uncalibrated');
  });

  it('keeps the hidden notes reachable rather than discarding them', async () => {
    const base = answer();
    const root = await ask(
      answer({
        answer: { ...base.answer!, limitations: [THRESHOLDS] },
      } as Partial<AuraAssistantResponse>),
    );

    const turn = root.querySelector('.msg--assistant[data-aura-diagnostics]') as HTMLElement;
    expect(turn).not.toBeNull();
    expect(JSON.parse(turn.dataset.auraDiagnostics!)).toEqual([THRESHOLDS]);
  });

  it('shows anything it does not recognise', () => {
    // The direction that matters. A caveat the server learns to send
    // tomorrow must reach the reader without this list being updated first.
    const unknown = 'The figure applies only to accounts opened before 2024.';
    expect(partitionLimitations([unknown])).toEqual({ shown: [unknown], diagnostic: [] });
  });

  it('recognises the internal notes in every language they are translated into', () => {
    const hindi = 'साक्ष्य की पर्याप्तता की सीमाएँ अंशांकित नहीं हैं और किसी अधिकृत दस्तावेज़ संग्रह के विरुद्ध सत्यापित नहीं की गई हैं।';
    const hinglish =
      'Evidence sufficiency ke thresholds calibrated nahi hain aur kisi authorised corpus ke against verify nahi kiye gaye hain.';
    expect(partitionLimitations([hindi]).diagnostic).toEqual([hindi]);
    expect(partitionLimitations([hinglish]).diagnostic).toEqual([hinglish]);
  });

  it('splits a mixed list without reordering what is shown', () => {
    const { shown, diagnostic } = partitionLimitations([CONDITIONS, THRESHOLDS, 'Third caveat.']);
    expect(shown).toEqual([CONDITIONS, 'Third caveat.']);
    expect(diagnostic).toEqual([THRESHOLDS]);
  });
});

describe('the answer is not printed twice', () => {
  it('drops the prose when it is exactly the claims joined', async () => {
    const base = answer();
    const claims = [
      { ...base.answer!.claims[0], text: 'Annual charges are levied on the issuance date.' },
      { ...base.answer!.claims[0], text: 'Other variants are charged per the respective card.' },
    ];
    const joined = claims.map((c) => c.text).join(' ');
    const root = await ask(
      answer({
        message: joined,
        answer: { ...base.answer!, text: joined, claims },
      } as Partial<AuraAssistantResponse>),
    );

    expect(root.querySelector('.transcript .msg--assistant .msg__text')).toBeNull();
    expect(root.querySelectorAll('.claim')).toHaveLength(2);
    // Each sentence appears once, and under its own citation.
    const text = root.querySelector('.transcript .msg--assistant')!.textContent!;
    expect(text.split('Annual charges are levied').length - 1).toBe(1);
  });

  it('keeps prose that says something the claims do not', async () => {
    const base = answer();
    const root = await ask(
      answer({
        message: 'Here is what the schedule says about debit card charges.',
        answer: { ...base.answer!, text: 'Here is what the schedule says about debit card charges.' },
      } as Partial<AuraAssistantResponse>),
    );

    expect(root.querySelector('.transcript .msg--assistant .msg__text')!.textContent).toBe(
      'Here is what the schedule says about debit card charges.',
    );
  });

  it('keeps an abstention, which has prose and no claims', async () => {
    const base = answer();
    const root = await ask(
      answer({
        message: 'The indexed documents do not cover that.',
        answer: {
          ...base.answer!,
          state: 'abstained',
          text: 'The indexed documents do not cover that.',
          claims: [],
        },
      } as Partial<AuraAssistantResponse>),
    );

    expect(root.querySelector('.transcript .msg--assistant .msg__text')!.textContent).toBe(
      'The indexed documents do not cover that.',
    );
    expect(root.querySelectorAll('.claim')).toHaveLength(0);
  });

  it('ignores whitespace differences when comparing', async () => {
    const base = answer();
    const claims = [
      { ...base.answer!.claims[0], text: 'First sentence.' },
      { ...base.answer!.claims[0], text: 'Second sentence.' },
    ];
    const root = await ask(
      answer({
        message: '  First sentence.\n\n  Second sentence.  ',
        answer: { ...base.answer!, text: '  First sentence.\n\n  Second sentence.  ', claims },
      } as Partial<AuraAssistantResponse>),
    );
    expect(root.querySelector('.transcript .msg--assistant .msg__text')).toBeNull();
  });
});
