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

/** Collapse whitespace so two renderings of the same sentences compare equal. */
function normalise(text: string): string {
  return text.replace(/\s+/g, ' ').trim();
}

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

/**
 * The last path segment of a URL, or null.
 *
 * Used only to label a link whose document has no recorded title. It is not
 * prettified — no dashes turned into spaces, no title casing — because a
 * tidied-up filename reads as the document's real name, and this is a bank's
 * fee schedule. Showing `consolidated-SOC-EN.pdf` tells the reader exactly
 * what they are about to open and claims nothing beyond it.
 */
function urlFilename(url: string | null): string | null {
  const safe = safeLinkUrl(url);
  if (!safe) return null;
  try {
    const segments = new URL(safe).pathname.split('/').filter(Boolean);
    return segments.length ? decodeURIComponent(segments[segments.length - 1]) : null;
  } catch {
    return null;
  }
}

/**
 * What to call a citation, and whether that name is the document's own.
 *
 * `document_title` is null for most of the current corpus, and the previous
 * label fell back to printing the whole PDF URL. That is what made a citation
 * read as a URL with text stuck on the end. The fallbacks here are all things
 * the document actually is -- its filename, the filename in its URL, the host
 * serving it -- never a title composed from them.
 */
function citationName(citation: AuraCitation): { text: string; isTitle: boolean } {
  if (citation.document_title) return { text: citation.document_title, isTitle: true };

  const filename = citation.document_filename ?? urlFilename(citation.source_url);
  if (filename) return { text: filename, isTitle: false };

  const safe = safeLinkUrl(citation.source_url);
  if (safe) {
    try {
      return { text: new URL(safe).hostname, isTitle: false };
    } catch {
      /* fall through to the generic label */
    }
  }
  return { text: 'Source', isTitle: false };
}

/**
 * One citation, as separate elements rather than one joined string.
 *
 * The href is `source_url` and nothing else. It always was -- the old
 * `— p. 4 (opens in a new tab)` that looked like it had been appended to the
 * URL was the anchor's *text*, built by joining the label parts with an em
 * dash while the label's first part was the raw URL. The parts are their own
 * elements now, so there is no string for a page number to be concatenated
 * into and no way for one to reach the href.
 */
function renderCitation(citation: AuraCitation, language: string): HTMLElement {
  const item = el('li', 'cite');
  const name = citationName(citation);

  const label = el('span', 'cite__label');
  label.append(el('span', name.isTitle ? 'cite__title' : 'cite__title cite__title--filename', name.text));

  if (typeof citation.page_number === 'number') {
    label.append(el('span', 'cite__sep', ' · '));
    label.append(el('span', 'cite__page', `${t(language, 'pageLabel')} ${citation.page_number}`));
  }

  const anchor = link(citation.source_url, '', language);
  // `link` puts the screen-reader note in already; the visible parts go before
  // it so the announced order is "name, page, opens in a new tab".
  anchor.prepend(label);
  item.append(anchor);

  const meta = el('span', 'cite__meta');
  if (citation.section_title) meta.append(el('span', undefined, citation.section_title));
  if (citation.effective_date) {
    if (meta.children.length) meta.append(el('span', 'cite__sep', ' · '));
    meta.append(
      el('span', undefined, `${t(language, 'effectiveFrom')} ${citation.effective_date}`),
    );
  }
  // Say that the title is missing rather than letting a filename stand in for
  // one silently. This is the customer-facing half of the server's
  // "citations are missing metadata" note, shown where it is actually useful.
  if (!name.isTitle) {
    if (meta.children.length) meta.append(el('span', 'cite__sep', ' · '));
    meta.append(el('span', 'cite__gap', t(language, 'titleUnavailable')));
  }
  if (meta.children.length) item.append(meta);

  return item;
}

function renderCitations(citations: AuraCitation[], language: string): HTMLElement | null {
  if (!citations.length) return null;

  const wrapper = el('div', 'cites');
  wrapper.append(el('div', 'cites__label', t(language, 'sources')));
  const list = el('ul');
  for (const citation of citations) list.append(renderCitation(citation, language));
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

/**
 * Phrases that identify a limitation as written for whoever runs AUra rather
 * than for the customer asking the question.
 *
 * Each entry is a distinctive fragment of one server message, in each language
 * that message is translated into. Fragments rather than whole strings because
 * two of these interpolate a count or a field list.
 *
 * The matching direction matters: a limitation is shown unless it is
 * recognised here. Getting this list wrong therefore shows a reader something
 * they did not need, which is the recoverable mistake. The opposite rule --
 * hide unless recognised -- would silently swallow the next caveat the server
 * learns to send, and in a fee schedule the caveat is frequently the part that
 * matters.
 *
 * Deliberately absent, and so still shown: the conditions-apply caveat ("read
 * the cited passage before relying on the figure"), the
 * evidence-is-in-another-language note, and the no-account-access limitation.
 * Those are for the customer.
 */
const DIAGNOSTIC_FRAGMENTS = [
  // STANDING_LIMITATION -- uncalibrated retrieval thresholds.
  'thresholds are uncalibrated structural',
  'सीमाएँ अंशांकित नहीं हैं',
  'thresholds calibrated nahi hain',
  // CITATION_METADATA_GAPS -- replaced by the per-citation note above.
  'missing metadata (',
  'मेटाडेटा उपलब्ध नहीं है (',
  'metadata maujood nahi hai (',
  // Server-side counts, emitted in English only.
  'were discarded because they',
  'text shaped like instructions to an assistant',
];

function isDiagnostic(line: string): boolean {
  const haystack = line.toLowerCase();
  return DIAGNOSTIC_FRAGMENTS.some((fragment) => haystack.includes(fragment.toLowerCase()));
}

/** Split limitations into what the customer is shown and what is kept back. */
export function partitionLimitations(lines: string[]): {
  shown: string[];
  diagnostic: string[];
} {
  const shown: string[] = [];
  const diagnostic: string[] = [];
  for (const line of lines) (isDiagnostic(line) ? diagnostic : shown).push(line);
  return { shown, diagnostic };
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
  //
  // For an answered turn it is frequently the claim sentences joined end to
  // end, and the claims are rendered again below -- each one with its own
  // citation. Printing both showed every sentence twice, with the second copy
  // interrupted by a Sources block, which is what made the answer look
  // garbled. When the prose carries nothing the claims do not, the claims win:
  // they are the same words with their evidence attached. Anything else -- a
  // summary, a lead-in, an abstention -- differs from the join and is kept.
  const claimsText = (answer?.claims ?? []).map((claim) => claim.text);
  const prose = normalise(content);
  const duplicatesClaims =
    claimsText.length > 0 && prose.length > 0 && prose === normalise(claimsText.join(' '));
  if (!duplicatesClaims) node.append(el('p', 'msg__text', content));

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

    const { shown, diagnostic } = partitionLimitations(answer.limitations);
    const limitations = renderBlock(t(answerLanguage, 'limitationsHeading'), shown);
    if (limitations) node.append(limitations);

    // Kept, not displayed. The server already records these against the
    // message; this keeps them reachable from the rendered turn for anyone
    // debugging an integration, without putting an internal note about
    // threshold calibration in front of someone asking about a card fee.
    if (diagnostic.length) node.dataset.auraDiagnostics = JSON.stringify(diagnostic);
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
