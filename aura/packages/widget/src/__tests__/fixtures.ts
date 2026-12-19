/**
 * A fake AUra API.
 *
 * Shapes are copied from the real responses in `apps/api/app/schemas/`, and
 * `tests/api/test_widget_api.py` is what proves the server actually sends
 * them. These fixtures let the widget's own behaviour be tested without a
 * database; they are not evidence that the contract matches, which is what
 * the contract tests are for.
 */

import type { AuraAssistantResponse, WidgetPublicConfig } from '../types';

export const WIDGET_ID = 'abcdefghijklmnopqrstuvwx';
export const API = 'https://api.example.test';

export function config(overrides: Partial<WidgetPublicConfig['appearance']> = {}): WidgetPublicConfig {
  return {
    widget_id: WIDGET_ID,
    disclaimer:
      'AUra provides general information from published banking documents. ' +
      'It cannot access your account, make transactions, or give financial advice.',
    max_messages: 50,
    appearance: {
      theme: 'light',
      accent_colour: '#7c3aed',
      position: 'bottom-right',
      assistant_name: null,
      welcome_message: null,
      launcher_label: null,
      logo_url: null,
      launcher_icon_url: null,
      show_header: true,
      footer_note: null,
      start_open: false,
      default_language: 'en',
      // Spelled the way the API spells it. It said 'hi_latn' here once, and
      // that single wrong character in a fixture is what let the widget ship
      // a 422 on every Hinglish question: the fake accepted what the real
      // server rejects. Verified against a live response in Request X.
      available_languages: ['en', 'hi', 'hi-latn'],
      suggested_questions: [],
      ...overrides,
    },
  };
}

export function answer(overrides: Partial<AuraAssistantResponse> = {}): AuraAssistantResponse {
  return {
    question: 'What is the annual fee?',
    intent: 'faq',
    status: 'completed',
    message: 'The annual fee on the Classic debit card is 199 rupees.',
    notes: [],
    official_urls: [],
    comparison: [],
    products: [],
    unresolved_reference: false,
    answer: {
      state: 'answered',
      text: 'The annual fee on the Classic debit card is 199 rupees.',
      language: 'en',
      conflicts: [],
      unanswered_aspects: [],
      limitations: [],
      claims: [
        {
          text: 'The annual fee on the Classic debit card is 199 rupees.',
          verbatim: true,
          aspect: 'fee',
          citations: [
            {
              document_title: 'Debit card charges',
              source_url: 'https://www.aubank.in/charges',
              section_title: 'Annual fees',
              page_number: 2,
              effective_date: '2026-04-01',
            },
          ],
        },
      ],
    },
    ...overrides,
  };
}

interface RouteOptions {
  configBody?: WidgetPublicConfig;
  assistant?: AuraAssistantResponse;
  /** Force a status for a path fragment, e.g. `{ '/session': 429 }`. */
  fail?: Record<string, number>;
}

/**
 * The languages `Language` accepts on the wire. A value outside this set is a
 * 422 from the real API, so it is a 422 here too -- a fake that is more
 * permissive than the server is a fake that hides bugs, which is exactly what
 * happened with `hi_latn`.
 */
const WIRE_LANGUAGES = new Set(['en', 'hi', 'hi-latn']);

/** Install a `fetch` that answers the widget's four endpoints. */
export function mockApi(options: RouteOptions = {}): {
  calls: string[];
  requests: { url: string; body: Record<string, unknown> }[];
  restore: () => void;
} {
  const calls: string[] = [];
  const requests: { url: string; body: Record<string, unknown> }[] = [];
  const original = globalThis.fetch;

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input.toString();
    calls.push(`${init?.method ?? 'GET'} ${url}`);

    let body: Record<string, unknown> = {};
    if (typeof init?.body === 'string') {
      try {
        body = JSON.parse(init.body) as Record<string, unknown>;
        requests.push({ url, body });
      } catch {
        /* not JSON; the widget never sends anything else */
      }
    }

    for (const [fragment, status] of Object.entries(options.fail ?? {})) {
      if (url.includes(fragment)) {
        return new Response(
          JSON.stringify({ error: { code: 'x', message: 'nope', correlation_id: 'c' } }),
          { status, headers: { 'Retry-After': '7', 'Content-Type': 'application/json' } },
        );
      }
    }

    const json = (body: unknown, status = 200) =>
      new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      });

    if (url.endsWith('/config')) return json(options.configBody ?? config());
    if (url.endsWith('/session')) {
      return json({ token: 'fake.session.token', expires_in: 1800, config: config() }, 201);
    }
    if (url.endsWith('/conversations')) return json({ id: 'conv-1' }, 201);
    if (url.includes('/messages') && !url.includes('/feedback')) {
      if (body.language !== undefined && !WIRE_LANGUAGES.has(String(body.language))) {
        return json(
          {
            error: {
              code: 'validation_error',
              message: 'Request validation failed.',
              correlation_id: 'c',
              details: { fields: [{ field: 'language', reason: 'enum' }] },
            },
          },
          422,
        );
      }
      const response = options.assistant ?? answer();
      return json(
        {
          conversation: { id: 'conv-1', title: 'x', message_count: 2 },
          user_message: { id: 'u1', role: 'user', content: 'q', response: null },
          assistant_message: {
            id: 'a1',
            role: 'assistant',
            content: response.message,
            response,
          },
          idempotent_replay: false,
        },
        201,
      );
    }
    if (url.includes('/feedback')) return json({ id: 'f1', rating: 'helpful' }, 201);

    return json({ error: { code: 'not_found', message: 'no route' } }, 404);
  }) as typeof fetch;

  return {
    calls,
    requests,
    restore: () => {
      globalThis.fetch = original;
    },
  };
}

/** Let queued microtasks and the widget's async start settle. */
export async function settle(times = 6): Promise<void> {
  for (let i = 0; i < times; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
}

export function shadow(): ShadowRoot {
  const host = document.querySelector('[data-aura-widget]');
  if (!host?.shadowRoot) throw new Error('widget host not found');
  return host.shadowRoot;
}
