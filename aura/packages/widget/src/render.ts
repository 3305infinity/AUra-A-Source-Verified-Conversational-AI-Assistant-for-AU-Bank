/**
 * Building DOM for an assistant turn.
 *
 * The one rule in this file
 * ------------------------
 * **No `innerHTML`, ever, anywhere.** Every piece of text reaches the page
 * through `textContent`, and every element is created with
 * `document.createElement`. There is no template string containing a `<` that
 * gets assigned to a node.
 *
 * This is not belt-and-braces. The content rendered here comes from crawled
 * banking documents — third-party HTML that Request S onwards treats as
 * untrusted — by way of an extractive answer provider that quotes source
 * sentences *verbatim*. A `<img onerror>` sitting in a crawled fee schedule
 * is reproduced exactly in a claim. `textContent` is what makes that a
 * harmless string of characters instead of a script running on the
 * customer's banking website.
 *
 * The same reasoning covers URLs: `safeLinkUrl` rejects anything that is not
 * http(s), so a `javascript:` href cannot arrive through a citation.
 *
 * Every external link gets `rel="noopener noreferrer"`. `noopener` because
 * `target="_blank"` otherwise hands the opened page a handle to the host
 * window; `noreferrer` because a bank's customer following a citation should
 * not leak the page they were reading.
 */

import { safeLinkUrl } from './config';
import { bcp47, t } from './i18n';
import type {
  AuraAssistantResponse,
  AuraCitation,
  AuraClaim,
  AuraComparisonRow,
} from './types';

/** `createElement` with class and text, which is most of what this file does. */
export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** An external link, or plain text when the URL is not safe to link. */
function link(url: string | null, label: string, language: string): HTMLElement {
  const safe = safeLinkUrl(url);
  if (!safe) return el('span', undefined, label);

  const anchor = el('a', undefined, label);
  anchor.href = safe;
  anchor.target = '_blank';
  anchor.rel = 'noopener noreferrer';
  // Sighted users see the new-tab behaviour from the browser; screen-reader
  // users get told, because an unannounced context switch is disorienting.
  const note = el('span', 'sr', ` (${t(language, 'sourceOpens')})`);
  anchor.append(note);
  return anchor;
}

function citationLabel(citation: AuraCitation, language: string): string {
  const parts = [citation.document_title ?? citation.source_url ?? 'Source'];
  if (citation.section_title) parts.push(citation.section_title);
  if (typeof citation.page_number === 'number') parts.push(`p. ${citation.page_number}`);
  if (citation.effective_date) {
    parts.push(`${t(language, 'effectiveFrom')} ${citation.effective_date}`);
  }
  return parts.join(' — ');
}

function renderCitations(citations: AuraCitation[], language: string): HTMLElement | null {
  if (!citations.length) return null;

  const wrapper = el('div', 'cites');
  wrapper.append(el('div', 'cites__label', t(language, 'sources')));
  const list = el('ul');
  for (const citation of citations) {
    const item = el('li', 'cite');
    item.append(link(citation.source_url, citationLabel(citation, language), language));
    list.append(item);
  }
  wrapper.append(list);
  return wrapper;
}

function renderClaims(claims: AuraClaim[], language: string): HTMLElement | null {
  if (!claims.length) return null;

  const list = el('ul', 'claims');
  for (const claim of claims) {
    const item = el('li', 'claim');
    const text = el('p', 'claim__text', claim.text);
    if (claim.continues_from_source === true) {
      // The retrieved span begins part-way through the source sentence, so
      // its opening words are missing. Said, never supplied, for the same
      // reason as the tail below.
      text.prepend(el('span', 'claim__continues', '[the source sentence starts earlier…] '));
    }
    if (claim.continues_in_source === true) {
      // The source sentence runs on past what was retrieved. Said, never
      // finished: completing it here would be the widget inventing bank
      // wording and showing it under a citation.
      text.append(el('span', 'claim__continues', ' […continues in the source]'));
    }
    item.append(text);
    const cites = renderCitations(claim.citations, language);
    if (cites) item.append(cites);
    list.append(item);
  }
  return list;
}

function renderBlock(
  heading: string,
  lines: string[],
  modifier?: string,
): HTMLElement | null {
  if (!lines.length) return null;

  const block = el('div', modifier ? `block ${modifier}` : 'block');
  block.append(el('p', 'block__heading', heading));
  const list = el('ul');
  for (const line of lines) list.append(el('li', undefined, line));
  block.append(list);
  return block;
}

function renderComparison(rows: AuraComparisonRow[]): HTMLElement | null {
  if (!rows.length) return null;

  const table = el('table', 'block');
  const head = el('thead');
  const headRow = el('tr');
  headRow.append(el('th', undefined, ''));
  for (const cell of rows[0].values) headRow.append(el('th', undefined, cell.product));
  head.append(headRow);
  table.append(head);

  const body = el('tbody');
  for (const row of rows) {
    const tr = el('tr');
    tr.append(el('th', undefined, row.attribute));
    for (const cell of row.values) {
      // A missing cell is rendered as an em dash rather than omitted. An
      // absent column silently shifts every value one product to the left,
      // which is how a comparison table states a fee for the wrong product.
      tr.append(el('td', undefined, cell.value ?? '—'));
    }
    body.append(tr);
  }
  table.append(body);
  return table;
}

/**
 * Render one assistant turn.
 *
 * `response` may be null for a stored turn whose payload no longer parses, in
 * which case the prose in `content` is all there is — which is the honest
 * degradation and is why `content` is a separate argument.
 */
export function renderAssistantTurn(
  content: string,
  response: AuraAssistantResponse | null,
  language: string,
): HTMLElement {
  const answerLanguage = response?.answer?.language ?? language;
  const node = el('div', 'msg msg--assistant');
  node.lang = bcp47(answerLanguage);

  const answer = response?.answer ?? null;

  // The prose. For an abstention or a refusal this is the whole message, and
  // it arrives already in the user's language from the server.
  node.append(el('p', 'msg__text', content));

  if (answer) {
    const claims = renderClaims(answer.claims, answerLanguage);
    if (claims) node.append(claims);

    for (const conflict of answer.conflicts) {
      const block = renderBlock(
        t(answerLanguage, 'conflictHeading'),
        [conflict.explanation, ...conflict.claims.map((claim) => claim.text)],
        'block--conflict',
      );
      if (block) node.append(block);
    }

    const unanswered = renderBlock(
      t(answerLanguage, 'unansweredHeading'),
      answer.unanswered_aspects,
    );
    if (unanswered) node.append(unanswered);

    const limitations = renderBlock(
      t(answerLanguage, 'limitationsHeading'),
      answer.limitations,
    );
    if (limitations) node.append(limitations);
  }

  const comparison = renderComparison(response?.comparison ?? []);
  if (comparison) node.append(comparison);

  const urls = response?.official_urls ?? [];
  if (urls.length) {
    const block = el('div', 'block');
    block.append(el('p', 'block__heading', t(answerLanguage, 'officialLinks')));
    const list = el('ul');
    for (const url of urls) {
      const item = el('li');
      item.append(link(url, url, answerLanguage));
      list.append(item);
    }
    block.append(list);
    node.append(block);
  }

  // A handoff is the one case where the widget adds a sentence of its own,
  // and it is a safety sentence rather than an answer: the server's message
  // says what AUra cannot do, and this says where to go instead.
  if (response?.intent === 'account_handoff') {
    node.append(el('p', 'feedback__note', t(answerLanguage, 'noAccountAccess')));
  }

  return node;
}

export function renderUserTurn(content: string, language: string): HTMLElement {
  const node = el('div', 'msg msg--user');
  node.lang = bcp47(language);
  node.append(el('p', 'msg__text', content));
  return node;
}
