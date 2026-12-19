/**
 * The widget's HTTP client.
 *
 * Responsibilities, in order of how much they matter:
 *
 * 1. **Hold the session and renew it before it expires.** A banking chat left
 *    open in a background tab for an hour must not greet the user's next
 *    question with "your session expired". The client renews at half the TTL
 *    and, if it is caught out anyway, retries a 401 exactly once after
 *    re-opening a session.
 * 2. **Turn every failure into something the UI can say out loud.** A network
 *    outage, a blocked request, a 429 and a 500 are four different sentences
 *    to a user. `AuraApiError.kind` is what the renderer switches on.
 * 3. **Never retry a question automatically.** Renewal retries are safe
 *    because opening a session has no side effect. Re-sending a question is
 *    not: it costs a retrieval round trip and could store a second answer.
 *    The user gets a Retry button instead, and the request carries a
 *    `client_message_id` so pressing it is idempotent server-side.
 *
 * `credentials` is never set on a request. The session is a bearer token in a
 * header; asking the browser to attach cookies to a cross-origin banking API
 * is exactly what the server's CORS policy refuses to permit.
 */

import type { AuraTurn, WidgetPublicConfig } from './types';

export type AuraErrorKind =
  | 'offline'
  | 'blocked'
  | 'rate_limited'
  | 'not_found'
  | 'unauthorised'
  | 'server'
  | 'unknown';

export class AuraApiError extends Error {
  readonly kind: AuraErrorKind;
  readonly status: number;
  /** Seconds to wait, from `Retry-After`. Only meaningful for rate limits. */
  readonly retryAfter: number | null;

  constructor(
    message: string,
    kind: AuraErrorKind,
    status = 0,
    retryAfter: number | null = null,
  ) {
    super(message);
    this.name = 'AuraApiError';
    this.kind = kind;
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

interface SessionState {
  token: string;
  /** Epoch milliseconds. */
  expiresAt: number;
}

function classify(status: number): AuraErrorKind {
  if (status === 401) return 'unauthorised';
  if (status === 403) return 'unauthorised';
  if (status === 404) return 'not_found';
  if (status === 429) return 'rate_limited';
  if (status >= 500) return 'server';
  return 'unknown';
}

export class AuraApi {
  private readonly baseUrl: string;
  private readonly widgetId: string;
  private session: SessionState | null = null;
  private opening: Promise<SessionState> | null = null;
  /** Aborted on `destroy`, which cancels every request in flight. */
  private readonly controller = new AbortController();
  private destroyed = false;

  constructor(baseUrl: string, widgetId: string) {
    this.baseUrl = baseUrl;
    this.widgetId = widgetId;
  }

  destroy(): void {
    this.destroyed = true;
    this.session = null;
    this.opening = null;
    this.controller.abort();
  }

  private url(path: string): string {
    return `${this.baseUrl}/api/v1/widget/${encodeURIComponent(this.widgetId)}${path}`;
  }

  private async send(
    path: string,
    init: RequestInit,
    token: string | null,
  ): Promise<Response> {
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (init.body !== undefined) headers['Content-Type'] = 'application/json';
    if (token) headers.Authorization = `Bearer ${token}`;

    let response: Response;
    try {
      response = await fetch(this.url(path), {
        ...init,
        headers,
        signal: this.controller.signal,
        // Explicit: no cookies, ever. See the module docstring.
        credentials: 'omit',
        mode: 'cors',
      });
    } catch (cause) {
      if (this.destroyed || (cause as Error)?.name === 'AbortError') {
        throw new AuraApiError('Widget was destroyed.', 'blocked');
      }
      // `fetch` rejects identically for "no network", "DNS failed", "CORS
      // refused" and "blocked by CSP". The browser deliberately does not say
      // which, so neither can this message -- claiming "you are offline"
      // when the real cause was a missing CSP `connect-src` would send an
      // integrator looking in the wrong place for an afternoon.
      throw new AuraApiError(
        'The assistant could not be reached. This can be a network problem, ' +
          'or the page may be blocking the request.',
        navigator.onLine === false ? 'offline' : 'blocked',
      );
    }
    return response;
  }

  private async fail(response: Response): Promise<AuraApiError> {
    const retryAfterHeader = response.headers.get('Retry-After');
    const retryAfter = retryAfterHeader ? Number.parseInt(retryAfterHeader, 10) : null;

    let message = `Request failed (${response.status}).`;
    try {
      const body = (await response.json()) as { error?: { message?: string } };
      if (typeof body?.error?.message === 'string') message = body.error.message;
    } catch {
      // A non-JSON error body is itself information -- usually a proxy or a
      // gateway rather than AUra. The status code still classifies it.
    }
    return new AuraApiError(
      message,
      classify(response.status),
      response.status,
      Number.isFinite(retryAfter) ? retryAfter : null,
    );
  }

  /** Fetch the public config. No session needed, so a page can paint first. */
  async loadConfig(): Promise<WidgetPublicConfig> {
    const response = await this.send('/config', { method: 'GET' }, null);
    if (!response.ok) throw await this.fail(response);
    return (await response.json()) as WidgetPublicConfig;
  }

  private async openSession(): Promise<SessionState> {
    // One in-flight handshake at a time. Without this, three queued requests
    // arriving after an expiry would open three sessions -- three synthetic
    // tenants, three rate-limit buckets, and two conversations nobody can
    // reach.
    if (this.opening) return this.opening;

    this.opening = (async () => {
      const response = await this.send('/session', { method: 'POST' }, null);
      if (!response.ok) throw await this.fail(response);
      const body = (await response.json()) as { token: string; expires_in: number };
      return {
        token: body.token,
        expiresAt: Date.now() + body.expires_in * 1000,
      };
    })();

    try {
      this.session = await this.opening;
      return this.session;
    } finally {
      this.opening = null;
    }
  }

  private async token(): Promise<string> {
    // Renew at half the TTL. Renewing on expiry would mean every long-idle
    // user pays a failed request first.
    const halfway = this.session
      ? this.session.expiresAt - (this.session.expiresAt - Date.now()) / 2
      : 0;
    if (!this.session || Date.now() >= halfway) {
      await this.openSession();
    }
    return this.session!.token;
  }

  private async authed(path: string, init: RequestInit): Promise<Response> {
    let response = await this.send(path, init, await this.token());

    if (response.status === 401) {
      // Caught out by an expiry the clock did not predict -- a suspended
      // laptop, a clock skew, a server restart with a rotated key. Re-open
      // once and retry. Exactly once: a second 401 is a real refusal, and
      // looping on it would hammer the session endpoint.
      this.session = null;
      response = await this.send(path, init, await this.token());
    }
    return response;
  }

  async startConversation(): Promise<string> {
    const response = await this.authed('/conversations', { method: 'POST' });
    if (!response.ok) throw await this.fail(response);
    return ((await response.json()) as { id: string }).id;
  }

  async ask(
    conversationId: string,
    question: string,
    language: string | null,
    clientMessageId: string,
  ): Promise<{ user: AuraTurn; assistant: AuraTurn }> {
    const response = await this.authed(
      `/conversations/${encodeURIComponent(conversationId)}/messages`,
      {
        method: 'POST',
        body: JSON.stringify({
          question,
          // `language: null` lets the server detect it, which is what the
          // "auto" case wants -- the server's detector is better than any
          // guess the widget could make from the keyboard layout.
          ...(language ? { language } : {}),
          // Makes Retry idempotent: the same id replays the stored answer
          // instead of asking again.
          client_message_id: clientMessageId,
        }),
      },
    );
    if (!response.ok) throw await this.fail(response);
    const body = (await response.json()) as {
      user_message: AuraTurn;
      assistant_message: AuraTurn;
    };
    return { user: body.user_message, assistant: body.assistant_message };
  }

  async sendFeedback(messageId: string, helpful: boolean): Promise<void> {
    const response = await this.authed(
      `/messages/${encodeURIComponent(messageId)}/feedback`,
      {
        method: 'PUT',
        body: JSON.stringify({ rating: helpful ? 'helpful' : 'not_helpful' }),
      },
    );
    if (!response.ok) throw await this.fail(response);
  }
}
