/**
 * Validating what the host page passed in.
 *
 * This runs on a stranger's website, inside their build, next to their code.
 * The options object may be assembled from a CMS field, a template variable
 * or a query string, so "the integrator typed it correctly" is not an
 * assumption worth making.
 *
 * Failures throw with a message naming the field and what was expected.
 * Silently falling back to a default would produce a widget that loads,
 * points at nothing, and reports no problem — the single most expensive
 * failure mode to debug from the outside.
 */

import type { AuraLanguage, AuraWidgetOptions } from './types';

export class AuraConfigError extends Error {
  constructor(message: string) {
    super(`[AuraWidget] ${message}`);
    this.name = 'AuraConfigError';
  }
}

/** Widget ids are URL-safe and at least 16 characters; the server enforces both. */
const WIDGET_ID = /^[A-Za-z0-9_-]{16,64}$/;

const LANGUAGES: readonly AuraLanguage[] = ['en', 'hi', 'hi-latn'];

export interface ResolvedOptions {
  widgetId: string;
  apiBaseUrl: string;
  container: HTMLElement | null;
  language: AuraLanguage | null;
  startOpen: boolean | null;
  onReady: ((config: never) => void) | null;
  onError: ((error: Error) => void) | null;
}

/**
 * Normalise an API base URL, refusing anything that is not plain http(s).
 *
 * `javascript:` is the one everybody checks for. The reason the check is an
 * allowlist rather than a denylist is the ones nobody remembers: `data:`,
 * `blob:`, `vbscript:`, and whatever a future browser adds. Two schemes are
 * permitted and everything else is refused by default.
 *
 * `http:` is allowed because local development runs on it. The production
 * guidance in `docs/widget-integration.md` is https-only, and a page served
 * over https cannot call an http API anyway — the browser blocks the mixed
 * content before this code would matter.
 */
export function normaliseBaseUrl(raw: unknown): string {
  if (typeof raw !== 'string' || raw.trim() === '') {
    throw new AuraConfigError('apiBaseUrl is required and must be a string.');
  }

  let parsed: URL;
  try {
    parsed = new URL(raw.trim());
  } catch {
    throw new AuraConfigError(
      `apiBaseUrl must be an absolute URL such as https://api.example.com (got ${JSON.stringify(raw)}).`,
    );
  }

  if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') {
    throw new AuraConfigError(
      `apiBaseUrl must use http or https, not ${parsed.protocol}`,
    );
  }

  // Trailing slash removed so callers can build paths with a leading slash
  // without producing a double one, which some proxies 404.
  return `${parsed.origin}${parsed.pathname.replace(/\/+$/, '')}`;
}

function resolveContainer(container: unknown): HTMLElement | null {
  if (container === undefined || container === null) return null;

  if (typeof container === 'string') {
    const found = document.querySelector(container);
    if (!found) {
      throw new AuraConfigError(
        `container selector ${JSON.stringify(container)} matched no element. ` +
          'Mount after the element exists, or omit container to float the widget.',
      );
    }
    return found as HTMLElement;
  }

  // `instanceof HTMLElement` fails across iframes and in some test
  // environments; a nodeType check is what actually holds.
  if (typeof container === 'object' && (container as Node).nodeType === 1) {
    return container as HTMLElement;
  }

  throw new AuraConfigError('container must be a CSS selector or an element.');
}

export function resolveOptions(options: AuraWidgetOptions): ResolvedOptions {
  if (!options || typeof options !== 'object') {
    throw new AuraConfigError('init() requires an options object.');
  }

  const { widgetId } = options;
  if (typeof widgetId !== 'string' || !WIDGET_ID.test(widgetId)) {
    throw new AuraConfigError(
      'widgetId is required and must be the id from your AUra dashboard.',
    );
  }

  const language =
    options.language === undefined || options.language === null
      ? null
      : LANGUAGES.includes(options.language)
        ? options.language
        : (() => {
            throw new AuraConfigError(
              `language must be one of ${LANGUAGES.join(', ')} (got ${JSON.stringify(options.language)}).`,
            );
          })();

  for (const name of ['onReady', 'onError'] as const) {
    const value = options[name];
    if (value !== undefined && value !== null && typeof value !== 'function') {
      throw new AuraConfigError(`${name} must be a function if provided.`);
    }
  }

  return {
    widgetId,
    apiBaseUrl: normaliseBaseUrl(options.apiBaseUrl),
    container: resolveContainer(options.container),
    language,
    startOpen: typeof options.startOpen === 'boolean' ? options.startOpen : null,
    onReady: (options.onReady as never) ?? null,
    onError: options.onError ?? null,
  };
}

/**
 * Accept a colour only if it is exactly `#rrggbb`.
 *
 * The server validates this too, and this is not redundant: the value is
 * interpolated into a stylesheet, and the cost of being wrong is CSS
 * injection into the host page. A value that reaches here having somehow
 * skipped the server check is dropped rather than trusted.
 */
export function safeAccent(value: string | null | undefined): string | null {
  if (typeof value !== 'string') return null;
  return /^#[0-9a-fA-F]{6}$/.test(value) ? value : null;
}

/**
 * Accept an image URL only if it is absolute https.
 *
 * Same reasoning as `safeAccent`: this lands in an `img src` on somebody
 * else's page. `data:` is refused along with everything else because an SVG
 * data URL can carry script.
 */
export function safeImageUrl(value: string | null | undefined): string | null {
  if (typeof value !== 'string' || value === '') return null;
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'https:' ? parsed.href : null;
  } catch {
    return null;
  }
}

/**
 * Accept a link destination only if it is http(s).
 *
 * Used for citation and official-source links, which come from indexed
 * documents — that is, from crawled third-party content, which Request S
 * onwards treats as untrusted data. A `javascript:` URL in a citation would
 * be a stored XSS delivered through the bank's own source documents.
 */
export function safeLinkUrl(value: string | null | undefined): string | null {
  if (typeof value !== 'string' || value === '') return null;
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:'
      ? parsed.href
      : null;
  } catch {
    return null;
  }
}
