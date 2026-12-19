/**
 * The single typed HTTP client. Nothing else in the app calls `fetch`.
 *
 * Responsibilities, all of them cross-cutting:
 *   - resolve the base URL from configuration, never a hard-coded port;
 *   - attach a bearer token when the host application supplies one;
 *   - enforce a timeout and honour an external abort signal;
 *   - turn every failure mode into an `AuraApiError`.
 *
 * ## Authentication
 *
 * The client holds no credentials of its own. A token *provider* is injected
 * (`configureApiClient`), so the Clerk integration — or any other issuer — owns
 * token lifetime and refresh. This client only ever reads the current value.
 *
 * In local development the token provider normally returns `null` and the Vite
 * dev proxy attaches the backend's auth-override headers server-side. That
 * keeps the shared secret out of the bundle; see `vite.config.ts`.
 */
import { AuraApiError, kindForStatus, parseErrorEnvelope } from './errors'

/** Resolves the current bearer token, or `null` when unauthenticated. */
export type TokenProvider = () => string | null | Promise<string | null>

export interface ApiClientConfig {
  /**
   * Base URL for API calls. Defaults to `VITE_API_BASE_URL`, falling back to
   * the relative `/api` the dev proxy serves. A relative default is what keeps
   * port 8000/8010 out of the source: in production this is set to the real
   * origin at build time.
   */
  baseUrl: string
  /** Milliseconds before an in-flight request is aborted. */
  timeoutMs: number
  getToken: TokenProvider
  /**
   * Called whenever the API answers 401.
   *
   * Session expiry is not a per-screen concern: a token can lapse between any
   * two requests, and every caller handling it separately would mean every
   * caller getting it slightly wrong. The auth layer registers one handler
   * here and shows a single "session has ended" state.
   *
   * The error is still thrown to the caller afterwards — this is a
   * notification, not interception.
   */
  onUnauthenticated: (() => void) | null
}

const DEFAULT_TIMEOUT_MS = 45_000

let config: ApiClientConfig = {
  baseUrl: import.meta.env.VITE_API_BASE_URL || '/api',
  timeoutMs: Number(import.meta.env.VITE_API_TIMEOUT_MS) || DEFAULT_TIMEOUT_MS,
  getToken: () => null,
  onUnauthenticated: null,
}

export function configureApiClient(next: Partial<ApiClientConfig>): void {
  config = { ...config, ...next }
}

export function getApiConfig(): Readonly<ApiClientConfig> {
  return config
}

function joinUrl(base: string, path: string): string {
  const trimmedBase = base.endsWith('/') ? base.slice(0, -1) : base
  const trimmedPath = path.startsWith('/') ? path : `/${path}`
  return `${trimmedBase}${trimmedPath}`
}

export interface RequestOptions {
  /** Caller's cancellation signal, merged with the internal timeout. */
  signal?: AbortSignal
  timeoutMs?: number
}

/**
 * Perform a JSON request and decode the response.
 *
 * The decoder is injected rather than asserted with `as T`, so a backend that
 * changes shape surfaces as a `malformed` error at the boundary instead of as
 * `undefined` deep inside a component.
 */
export async function requestJson<T>(
  path: string,
  init: RequestInit,
  decode: (body: unknown) => T,
  options: RequestOptions = {},
): Promise<T> {
  const timeoutMs = options.timeoutMs ?? config.timeoutMs
  const timeoutController = new AbortController()

  // Distinguishes "we timed out" from "the caller cancelled". Without this flag
  // both arrive as the same AbortError and the UI would show a timeout message
  // for a request the user themselves superseded.
  let timedOut = false
  const timer = setTimeout(() => {
    timedOut = true
    timeoutController.abort()
  }, timeoutMs)

  const onExternalAbort = () => timeoutController.abort()
  if (options.signal) {
    if (options.signal.aborted) {
      clearTimeout(timer)
      throw new AuraApiError('cancelled', 'Request cancelled.')
    }
    options.signal.addEventListener('abort', onExternalAbort, { once: true })
  }

  const headers = new Headers(init.headers)
  headers.set('Accept', 'application/json')
  // FormData is excluded deliberately. The browser sets `multipart/form-data`
  // *with the generated boundary* when Content-Type is absent; setting it here
  // produces a header with no boundary, and the server then fails to parse a
  // body that is perfectly well formed. The symptom is a 422 that looks like a
  // validation bug and is not one.
  const isFormData = typeof FormData !== 'undefined' && init.body instanceof FormData
  if (init.body !== undefined && !isFormData && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const token = await config.getToken()
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  let response: Response
  try {
    response = await fetch(joinUrl(config.baseUrl, path), {
      ...init,
      headers,
      signal: timeoutController.signal,
    })
  } catch {
    // The thrown value is not inspected: an AbortError from a timeout and one
    // from a caller cancellation are indistinguishable, so the flags captured
    // above are what decide which error this becomes.
    if (timedOut) {
      throw new AuraApiError(
        'timeout',
        'The request took too long and was stopped. The service may be busy.',
      )
    }
    if (options.signal?.aborted) {
      throw new AuraApiError('cancelled', 'Request cancelled.')
    }
    // A CORS rejection is indistinguishable from an offline host here; the
    // browser deliberately withholds the difference.
    throw new AuraApiError(
      'network',
      'Could not reach the AUra service. Check your connection and try again.',
    )
  } finally {
    clearTimeout(timer)
    options.signal?.removeEventListener('abort', onExternalAbort)
  }

  let body: unknown = null
  const text = await response.text()
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = null
    }
  }

  if (!response.ok) {
    const detail = parseErrorEnvelope(body)
    const kind = kindForStatus(response.status)
    if (kind === 'unauthenticated') {
      // Notify, then throw as usual. A handler that itself throws must not
      // turn an ordinary 401 into an unhandled rejection somewhere else.
      try {
        config.onUnauthenticated?.()
      } catch {
        // Nothing useful to do here, and the real error is the 401 below.
      }
    }
    throw new AuraApiError(kind, detail?.message ?? fallbackMessage(kind, response.status), {
      status: response.status,
      code: detail?.code ?? null,
      correlationId: detail?.correlation_id || null,
      details: detail?.details ?? null,
    })
  }

  try {
    return decode(body)
  } catch (error) {
    throw new AuraApiError(
      'malformed',
      'The service returned a response AUra could not read.',
      { status: response.status, details: { reason: String(error) } },
    )
  }
}

/** Used when the server did not supply the standard envelope. */
function fallbackMessage(kind: ReturnType<typeof kindForStatus>, status: number): string {
  switch (kind) {
    case 'unauthenticated':
      return 'Your session is not valid. Please sign in again.'
    case 'forbidden':
      return 'You do not have access to this.'
    case 'not_found':
      return 'Not found.'
    case 'validation':
      return 'AUra sent a request the service rejected.'
    case 'rate_limited':
      return 'Too many requests. Please wait a moment and try again.'
    case 'unavailable':
      return 'The service is temporarily unavailable. Please try again shortly.'
    default:
      return `The service returned an unexpected error (${status}).`
  }
}
