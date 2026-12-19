/**
 * Error model for the API client.
 *
 * Every failure the UI can encounter is funnelled into one `AuraApiError` so a
 * component never has to branch on `instanceof TypeError` versus a status code
 * versus an aborted signal. `kind` is what the UI switches on; `code` and
 * `correlationId` are what a user reports to support.
 */
import type { ApiErrorCode, ApiErrorDetail, ApiErrorEnvelope } from './types'

export type ApiErrorKind =
  /** 401 — no credentials, or they expired. */
  | 'unauthenticated'
  /** 403 — authenticated, but not permitted. */
  | 'forbidden'
  /** 404 — also what a resource belonging to another tenant returns. */
  | 'not_found'
  /** 422 — request shape rejected. A frontend bug, not a user error. */
  | 'validation'
  /** 429 — rate limited. */
  | 'rate_limited'
  /**
   * 502, 503 or 504 — a dependency AUra sits behind or in front of is down:
   * a provider (embeddings, search), or the gateway's own upstream.
   * Retryable.
   */
  | 'unavailable'
  /** 5xx other than 502/503/504 — the service itself failed. */
  | 'server'
  /** Request exceeded the client timeout. */
  | 'timeout'
  /** Caller aborted — a superseded or cancelled request. Never shown. */
  | 'cancelled'
  /** Could not reach the server at all: offline, DNS, refused, CORS block. */
  | 'network'
  /** 2xx whose body did not parse as the expected shape. */
  | 'malformed'

export class AuraApiError extends Error {
  readonly kind: ApiErrorKind
  readonly status: number | null
  readonly code: ApiErrorCode | string | null
  readonly correlationId: string | null
  readonly details: Record<string, unknown> | null

  constructor(
    kind: ApiErrorKind,
    message: string,
    options: {
      status?: number | null
      code?: ApiErrorCode | string | null
      correlationId?: string | null
      details?: Record<string, unknown> | null
    } = {},
  ) {
    super(message)
    this.name = 'AuraApiError'
    this.kind = kind
    this.status = options.status ?? null
    this.code = options.code ?? null
    this.correlationId = options.correlationId ?? null
    this.details = options.details ?? null
  }

  /**
   * Whether offering a retry button makes sense. A 422 is excluded on purpose:
   * resending an identically malformed request cannot succeed.
   */
  get retryable(): boolean {
    return (
      this.kind === 'timeout' ||
      this.kind === 'network' ||
      this.kind === 'rate_limited' ||
      this.kind === 'unavailable' ||
      this.kind === 'server'
    )
  }

  /** True when the user needs to sign in again rather than retry. */
  get requiresAuth(): boolean {
    return this.kind === 'unauthenticated'
  }
}

/** Map an HTTP status to the kind the UI switches on. */
export function kindForStatus(status: number): ApiErrorKind {
  if (status === 401) return 'unauthenticated'
  if (status === 403) return 'forbidden'
  if (status === 404) return 'not_found'
  if (status === 422) return 'validation'
  if (status === 429) return 'rate_limited'
  // 502/504 come from a gateway, not from the application: nginx and
  // CloudFront sit in front of the API in production (`docs/deployment.md`),
  // and the Vite dev proxy stands in for them locally. To the user they mean
  // the same thing as a 503 — the service is down and retrying may work —
  // so mapping them to `server` would show "an unexpected error (502)" for
  // the single most expected failure of a deployed system.
  if (status === 502 || status === 503 || status === 504) return 'unavailable'
  if (status >= 500) return 'server'
  return 'server'
}

/**
 * Parse the backend's error envelope.
 *
 * Returns `null` rather than throwing when the body is not an envelope — an
 * error response is exactly the situation where a proxy or gateway may return
 * HTML, and failing to parse it must not mask the status code.
 */
export function parseErrorEnvelope(body: unknown): ApiErrorDetail | null {
  if (typeof body !== 'object' || body === null) return null
  const envelope = body as Partial<ApiErrorEnvelope>
  const detail = envelope.error
  if (typeof detail !== 'object' || detail === null) return null
  if (typeof detail.code !== 'string' || typeof detail.message !== 'string') return null
  return {
    code: detail.code,
    message: detail.message,
    correlation_id: typeof detail.correlation_id === 'string' ? detail.correlation_id : '',
    details:
      typeof detail.details === 'object' && detail.details !== null ? detail.details : null,
  }
}
