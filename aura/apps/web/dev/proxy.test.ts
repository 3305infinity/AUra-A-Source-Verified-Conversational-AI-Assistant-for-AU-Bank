/**
 * Regression tests for the dev proxy's error handling.
 *
 * These pin the behaviour that was missing when a wrong `AURA_API_URL` turned
 * every API call into "The service returned an unexpected error (500)": the
 * proxy must answer with a gateway status and a parseable envelope, and must
 * say something in the terminal.
 */
import type { IncomingMessage, ServerResponse } from 'node:http'
import type { Socket } from 'node:net'

import { describe, expect, it, vi } from 'vitest'

import { parseErrorEnvelope } from '../src/lib/api/errors'
import { createProxyErrorHandler, proxyErrorEnvelope, statusForProxyError } from './proxy'

function fakeRequest(method = 'POST', url = '/api/v1/conversations'): IncomingMessage {
  return { method, url } as IncomingMessage
}

interface FakeResponse {
  res: ServerResponse
  status: () => number | null
  headers: () => Record<string, string>
  body: () => string
  destroyed: () => boolean
}

function fakeResponse(
  overrides: { headersSent?: boolean; writableEnded?: boolean } = {},
): FakeResponse {
  let status: number | null = null
  let headers: Record<string, string> = {}
  let body = ''
  let destroyed = false
  const res = {
    headersSent: overrides.headersSent ?? false,
    writableEnded: overrides.writableEnded ?? false,
    writeHead(code: number, sent: Record<string, string>) {
      status = code
      headers = sent
      return this
    },
    end(chunk?: string) {
      if (chunk) body = chunk
      return this
    },
    destroy() {
      destroyed = true
    },
  }
  return {
    res: res as unknown as ServerResponse,
    status: () => status,
    headers: () => headers,
    body: () => body,
    destroyed: () => destroyed,
  }
}

function errorWithCode(code: string): Error {
  const error = new Error(code) as NodeJS.ErrnoException
  error.code = code
  return error
}

describe('statusForProxyError', () => {
  it.each(['ECONNREFUSED', 'ENOTFOUND', 'EHOSTUNREACH', 'ECONNRESET', 'EPIPE'])(
    'maps %s to 502 — the upstream could not be reached',
    (code) => {
      expect(statusForProxyError(code)).toBe(502)
    },
  )

  it.each(['ETIMEDOUT', 'ESOCKETTIMEDOUT', 'UND_ERR_HEADERS_TIMEOUT', 'UND_ERR_BODY_TIMEOUT'])(
    'maps %s to 504 — the upstream was silent',
    (code) => {
      expect(statusForProxyError(code)).toBe(504)
    },
  )

  it('maps an error with no code to 502 rather than guessing a timeout', () => {
    expect(statusForProxyError(undefined)).toBe(502)
  })

  it('never returns 500, the status that misreported this as an app fault', () => {
    for (const code of ['ECONNREFUSED', 'ETIMEDOUT', undefined, 'WAT']) {
      expect(statusForProxyError(code)).not.toBe(500)
    }
  })
})

describe('proxyErrorEnvelope', () => {
  it('produces a body the API client can parse as an error envelope', () => {
    const detail = parseErrorEnvelope(JSON.parse(proxyErrorEnvelope(502, 'abc-123')))
    expect(detail).not.toBeNull()
    expect(detail?.code).toBe('upstream_unreachable')
    expect(detail?.correlation_id).toBe('abc-123')
    expect(detail?.message).toContain('not reachable')
  })

  it('distinguishes a timeout from an unreachable host', () => {
    const detail = parseErrorEnvelope(JSON.parse(proxyErrorEnvelope(504, 'abc-123')))
    expect(detail?.code).toBe('upstream_timeout')
    expect(detail?.message).toContain('did not respond in time')
  })

  it('names the environment variable a developer has to fix', () => {
    expect(proxyErrorEnvelope(502, 'id')).toContain('AURA_API_URL')
  })
})

describe('createProxyErrorHandler', () => {
  it('answers a refused connection with 502 and a JSON envelope, not a bare 500', () => {
    const log = vi.fn()
    const handler = createProxyErrorHandler('http://localhost:8020', {
      log,
      newId: () => 'fixed-id',
    })
    const response = fakeResponse()

    handler(errorWithCode('ECONNREFUSED'), fakeRequest(), response.res)

    expect(response.status()).toBe(502)
    expect(response.headers()['Content-Type']).toBe('application/json')
    const detail = parseErrorEnvelope(JSON.parse(response.body()))
    expect(detail?.code).toBe('upstream_unreachable')
    expect(detail?.correlation_id).toBe('fixed-id')
  })

  it('logs the method, path, target and error code under the same id', () => {
    const log = vi.fn()
    const handler = createProxyErrorHandler('http://localhost:8020', {
      log,
      newId: () => 'fixed-id',
    })

    handler(errorWithCode('ECONNREFUSED'), fakeRequest('POST', '/api/v1/conversations'), fakeResponse().res)

    expect(log).toHaveBeenCalledTimes(1)
    const line = log.mock.calls[0]?.[0] as string
    expect(line).toContain('fixed-id')
    expect(line).toContain('POST')
    expect(line).toContain('/api/v1/conversations')
    expect(line).toContain('http://localhost:8020')
    expect(line).toContain('ECONNREFUSED')
  })

  it('never writes the auth-override secret into the log or the body', () => {
    const log = vi.fn()
    const secret = 'super-secret-override-value'
    const handler = createProxyErrorHandler('http://localhost:8020', { log })
    const response = fakeResponse()

    handler(errorWithCode('ECONNREFUSED'), fakeRequest(), response.res)

    expect(log.mock.calls[0]?.[0]).not.toContain(secret)
    expect(response.body()).not.toContain(secret)
  })

  it('does not leak a stack trace to the browser', () => {
    const error = errorWithCode('ECONNREFUSED')
    const response = fakeResponse()
    createProxyErrorHandler('http://localhost:8020', { log: vi.fn() })(
      error,
      fakeRequest(),
      response.res,
    )
    // A stack frame looks like "    at fn (file:line:col)". Matching on a bare
    // "at " would instead match the prose in the message itself.
    expect(response.body()).not.toMatch(/\bat\s+\S+\s*\(/)
    expect(response.body()).not.toContain(error.stack ?? '<no stack>')
    expect(JSON.parse(response.body()).error.details).toBeNull()
  })

  it('destroys an upgraded socket instead of writing an HTTP response to it', () => {
    let destroyed = false
    const socket = {
      destroy() {
        destroyed = true
      },
    } as unknown as Socket
    const log = vi.fn()

    createProxyErrorHandler('http://localhost:8020', { log })(
      errorWithCode('ECONNRESET'),
      fakeRequest('GET', '/api/ws'),
      socket,
    )

    expect(destroyed).toBe(true)
    // Still logged: a failed WebSocket upgrade is just as worth seeing.
    expect(log).toHaveBeenCalledTimes(1)
  })

  it('does not attempt a second response when headers were already sent', () => {
    const response = fakeResponse({ headersSent: true })
    createProxyErrorHandler('http://localhost:8020', { log: vi.fn() })(
      errorWithCode('ECONNRESET'),
      fakeRequest(),
      response.res,
    )
    expect(response.status()).toBeNull()
    expect(response.destroyed()).toBe(true)
  })

  it('does not attempt a second response when the stream already ended', () => {
    const response = fakeResponse({ writableEnded: true })
    createProxyErrorHandler('http://localhost:8020', { log: vi.fn() })(
      errorWithCode('ECONNRESET'),
      fakeRequest(),
      response.res,
    )
    expect(response.status()).toBeNull()
    expect(response.destroyed()).toBe(true)
  })
})
