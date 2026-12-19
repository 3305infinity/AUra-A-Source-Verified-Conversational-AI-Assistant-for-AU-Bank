/**
 * Error handling for the Vite dev server's `/api` proxy.
 *
 * This module runs in the dev server's **Node** process only. It is imported
 * by `vite.config.ts` and by nothing under `src/` that the browser loads, so
 * it never reaches the production bundle.
 *
 * ## Why this exists
 *
 * `http-proxy` emits `error` when it cannot complete a request — the backend
 * is not running, `AURA_API_URL` points at the wrong port, DNS fails, the
 * upstream hangs up. With no listener for that event Vite answers with a bare
 * `500` and an empty `text/plain` body.
 *
 * That default is actively misleading in two ways:
 *
 * 1. `500` claims the *application* failed. Nothing reached the application.
 *    The client cannot distinguish it from a genuine backend fault, so a
 *    misconfigured port is reported to the user as "The service returned an
 *    unexpected error (500)".
 * 2. The empty body carries no code, no message and no id, and nothing is
 *    written to the terminal, so the failure is invisible on both sides.
 *
 * The handler below answers with the gateway status the situation actually
 * warrants and the application's own error envelope, and logs a matching id.
 */
import { randomUUID } from 'node:crypto'
import type { IncomingMessage, ServerResponse } from 'node:http'
import type { Socket } from 'node:net'

/** Node socket error codes that mean "the upstream did not answer in time". */
const TIMEOUT_CODES = new Set([
  'ETIMEDOUT',
  'ESOCKETTIMEDOUT',
  'UND_ERR_HEADERS_TIMEOUT',
  'UND_ERR_BODY_TIMEOUT',
])

/**
 * Map a Node socket error to a gateway status.
 *
 * `504` when the upstream was reachable but silent, `502` for every other
 * failure to reach it (`ECONNREFUSED`, `ENOTFOUND`, `EHOSTUNREACH`,
 * `ECONNRESET`, ...). Both map to the client's retryable `unavailable` kind;
 * see `src/lib/api/errors.ts`.
 */
export function statusForProxyError(code: string | undefined): 502 | 504 {
  return code !== undefined && TIMEOUT_CODES.has(code) ? 504 : 502
}

/** The body shape `parseErrorEnvelope` in `src/lib/api/errors.ts` accepts. */
export function proxyErrorEnvelope(
  status: 502 | 504,
  correlationId: string,
): string {
  return JSON.stringify({
    error: {
      code: status === 504 ? 'upstream_timeout' : 'upstream_unreachable',
      message:
        status === 504
          ? 'The AUra API did not respond in time.'
          : 'The AUra API is not reachable. Check that the backend is running ' +
            'and that AURA_API_URL points at it.',
      correlation_id: correlationId,
      details: null,
    },
  })
}

export interface ProxyErrorHandlerOptions {
  /** Injected so tests can assert the log line without capturing stderr. */
  log?: (message: string) => void
  /** Injected so tests can assert a stable id. */
  newId?: () => string
}

/**
 * Build the `proxy.on('error', ...)` listener for a given target.
 *
 * @param target The upstream origin, used only in the terminal log line.
 */
export function createProxyErrorHandler(
  target: string,
  options: ProxyErrorHandlerOptions = {},
): (error: Error, req: IncomingMessage, res: ServerResponse | Socket) => void {
  const log = options.log ?? ((message: string) => console.error(message))
  const newId = options.newId ?? randomUUID

  return (error, req, res) => {
    const code = (error as NodeJS.ErrnoException).code
    const status = statusForProxyError(code)
    // The same id reaches the terminal and the browser, so a failure a
    // developer reports can be found in the dev-server output.
    const correlationId = newId()

    // The target is infrastructure detail, and this is exactly the detail
    // being debugged. It is safe here and only here: this proxy runs on a
    // developer's own machine and is absent from production builds. The
    // auth-override secret is never included.
    log(
      `aura-proxy ${correlationId} ${req.method ?? 'GET'} ${req.url ?? ''} ` +
        `-> ${target} failed: ${code ?? error.message}`,
    )

    // `res` is a plain Socket for an upgraded (WebSocket) request, which
    // cannot carry an HTTP response, and may already be partially written if
    // the upstream died mid-stream. Neither case can be answered.
    if (!('writeHead' in res) || res.headersSent || res.writableEnded) {
      res.destroy()
      return
    }

    res.writeHead(status, { 'Content-Type': 'application/json' })
    res.end(proxyErrorEnvelope(status, correlationId))
  }
}
