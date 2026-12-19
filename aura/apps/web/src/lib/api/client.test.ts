import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { configureApiClient, requestJson } from './client'
import { postAnswer, postAssistantQuery } from './endpoints'
import { AuraApiError } from './errors'
import {
  makeAnswerResponse,
  makeAssistantResponse,
  makeComparisonResponse,
  makeEmiResponse,
} from '@/test/factories'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function errorEnvelope(code: string, message: string) {
  return { error: { code, message, correlation_id: 'abc123', details: null } }
}

describe('API client', () => {
  beforeEach(() => {
    configureApiClient({ baseUrl: '/api', timeoutMs: 5000, getToken: () => null })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  describe('request shaping', () => {
    it('sends the question under `question`, not `query`', async () => {
      const fetchMock = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValue(jsonResponse(makeAnswerResponse()))

      await postAnswer({ question: 'What is the annual debit card fee?' })

      const [, init] = fetchMock.mock.calls[0]!
      const body = JSON.parse(String(init?.body))
      expect(body).toEqual({ question: 'What is the annual debit card fee?' })
      expect(body.query).toBeUndefined()
    })

    it('omits unset optional fields, because the backend forbids extras', async () => {
      const fetchMock = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValue(jsonResponse(makeAnswerResponse()))

      await postAnswer({ question: 'Hello', language: null, top_k: null })

      const body = JSON.parse(String(fetchMock.mock.calls[0]![1]?.body))
      expect(Object.keys(body)).toEqual(['question'])
    })

    it('passes the selected language through', async () => {
      const fetchMock = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValue(jsonResponse(makeAnswerResponse()))

      await postAnswer({ question: 'Hello', language: 'hi-latn' })

      const body = JSON.parse(String(fetchMock.mock.calls[0]![1]?.body))
      expect(body.language).toBe('hi-latn')
    })

    it('attaches a bearer token when one is available', async () => {
      configureApiClient({ getToken: () => 'token-value' })
      const fetchMock = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValue(jsonResponse(makeAnswerResponse()))

      await postAnswer({ question: 'Hello' })

      const headers = fetchMock.mock.calls[0]![1]?.headers as Headers
      expect(headers.get('Authorization')).toBe('Bearer token-value')
    })

    it('sends no Authorization header when unauthenticated', async () => {
      const fetchMock = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValue(jsonResponse(makeAnswerResponse()))

      await postAnswer({ question: 'Hello' })

      const headers = fetchMock.mock.calls[0]![1]?.headers as Headers
      expect(headers.has('Authorization')).toBe(false)
    })

    it('uses the configured base URL rather than a hard-coded port', async () => {
      configureApiClient({ baseUrl: 'https://api.example.com/api' })
      const fetchMock = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValue(jsonResponse(makeAnswerResponse()))

      await postAnswer({ question: 'Hello' })

      expect(fetchMock.mock.calls[0]![0]).toBe('https://api.example.com/api/v1/answers')
    })
  })

  describe('error mapping', () => {
    const cases = [
      { status: 401, kind: 'unauthenticated', retryable: false, requiresAuth: true },
      { status: 403, kind: 'forbidden', retryable: false, requiresAuth: false },
      { status: 404, kind: 'not_found', retryable: false, requiresAuth: false },
      { status: 422, kind: 'validation', retryable: false, requiresAuth: false },
      { status: 429, kind: 'rate_limited', retryable: true, requiresAuth: false },
      // 502/503/504 all mean "a dependency is down, retrying may work". 502
      // and 504 come from the gateway in front of the API (nginx, CloudFront,
      // or the Vite dev proxy); treating them as `server` showed the user
      // "an unexpected error (502)" for an ordinary backend restart.
      { status: 502, kind: 'unavailable', retryable: true, requiresAuth: false },
      { status: 503, kind: 'unavailable', retryable: true, requiresAuth: false },
      { status: 504, kind: 'unavailable', retryable: true, requiresAuth: false },
      { status: 500, kind: 'server', retryable: true, requiresAuth: false },
    ] as const

    for (const expected of cases) {
      it(`maps ${expected.status} to "${expected.kind}"`, async () => {
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(
          jsonResponse(errorEnvelope('some_code', 'Backend message.'), expected.status),
        )

        const error = await postAnswer({ question: 'Hello' }).catch((caught) => caught)

        expect(error).toBeInstanceOf(AuraApiError)
        expect(error.kind).toBe(expected.kind)
        expect(error.status).toBe(expected.status)
        expect(error.retryable).toBe(expected.retryable)
        expect(error.requiresAuth).toBe(expected.requiresAuth)
      })
    }

    it('surfaces the backend message and correlation ID', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        jsonResponse(
          errorEnvelope('provider_unavailable', 'Search is temporarily unavailable.'),
          503,
        ),
      )

      const error = await postAnswer({ question: 'Hello' }).catch((caught) => caught)

      expect(error.message).toBe('Search is temporarily unavailable.')
      expect(error.correlationId).toBe('abc123')
      expect(error.code).toBe('provider_unavailable')
    })

    it('still classifies the status when the body is not the error envelope', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response('<html>502 Bad Gateway</html>', { status: 502 }),
      )

      const error = await postAnswer({ question: 'Hello' }).catch((caught) => caught)

      expect(error.kind).toBe('unavailable')
      expect(error.correlationId).toBeNull()
    })

    it('classifies an unparseable 500 as a server fault, not as unavailable', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response('<html>500</html>', { status: 500 }),
      )

      const error = await postAnswer({ question: 'Hello' }).catch((caught) => caught)

      expect(error.kind).toBe('server')
      expect(error.message).toContain('500')
    })

    it('reads the dev proxy\'s upstream envelope rather than a generic message', async () => {
      // The exact body `src/dev/devProxy.ts` returns when the backend is down.
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        jsonResponse(
          {
            error: {
              code: 'upstream_unreachable',
              message: 'The AUra API is not reachable.',
              correlation_id: 'proxy-id-1',
              details: null,
            },
          },
          502,
        ),
      )

      const error = await postAnswer({ question: 'Hello' }).catch((caught) => caught)

      expect(error.kind).toBe('unavailable')
      expect(error.code).toBe('upstream_unreachable')
      expect(error.correlationId).toBe('proxy-id-1')
      expect(error.message).toBe('The AUra API is not reachable.')
      // The failure this whole change exists to prevent.
      expect(error.message).not.toContain('unexpected error')
    })

    it('reports an unreachable server as a network failure', async () => {
      vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'))

      const error = await postAnswer({ question: 'Hello' }).catch((caught) => caught)

      expect(error.kind).toBe('network')
      expect(error.retryable).toBe(true)
    })

    it('rejects a 200 whose body is not the expected shape', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse({ unexpected: true }))

      const error = await postAnswer({ question: 'Hello' }).catch((caught) => caught)

      expect(error.kind).toBe('malformed')
    })
  })

  describe('cancellation and timeout', () => {
    it('reports a caller abort as "cancelled", never as an error to show', async () => {
      const controller = new AbortController()
      // Mirrors real `fetch`, which rejects immediately when handed a signal
      // that is already aborted. The client registers its abort bridge
      // synchronously but only calls fetch after awaiting the token provider,
      // so an abort in that window arrives *before* the request is issued —
      // a listener-only mock would hang there forever.
      vi.spyOn(globalThis, 'fetch').mockImplementation(
        (_input, init) =>
          new Promise((_resolve, reject) => {
            const fail = () => reject(new DOMException('Aborted', 'AbortError'))
            if (init?.signal?.aborted) {
              fail()
              return
            }
            init?.signal?.addEventListener('abort', fail)
          }),
      )

      const pending = postAnswer({ question: 'Hello' }, { signal: controller.signal })
      controller.abort()

      const error = await pending.catch((caught) => caught)
      expect(error.kind).toBe('cancelled')
      expect(error.retryable).toBe(false)
    })

    it('refuses immediately when handed an already-aborted signal', async () => {
      const controller = new AbortController()
      controller.abort()
      const fetchMock = vi.spyOn(globalThis, 'fetch')

      const error = await postAnswer({ question: 'Hello' }, { signal: controller.signal }).catch(
        (caught) => caught,
      )

      expect(error.kind).toBe('cancelled')
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('distinguishes a timeout from a cancellation', async () => {
      vi.spyOn(globalThis, 'fetch').mockImplementation(
        (_input, init) =>
          new Promise((_resolve, reject) => {
            init?.signal?.addEventListener('abort', () =>
              reject(new DOMException('Aborted', 'AbortError')),
            )
          }),
      )

      // `decode` here is the identity, so the success type is `unknown` and the
      // union with the rejection value stays `unknown`. Cast the settled value.
      const error = (await requestJson('/v1/answers', { method: 'POST' }, (body) => body, {
        timeoutMs: 10,
      }).catch((caught: unknown) => caught)) as AuraApiError

      expect(error.kind).toBe('timeout')
      expect(error.retryable).toBe(true)
    })
  })
})

describe('assistant endpoint', () => {
  beforeEach(() => {
    configureApiClient({ baseUrl: '/api', timeoutMs: 5000, getToken: () => null })
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('posts to /v1/assistant/query', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(jsonResponse(makeAssistantResponse()))

    await postAssistantQuery({ question: 'Hello' })

    expect(fetchMock.mock.calls[0]![0]).toBe('/api/v1/assistant/query')
  })

  it('omits the calculation block when nothing was supplied', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(jsonResponse(makeAssistantResponse()))

    // An empty object must not become `calculation: {}` — the backend forbids
    // extra keys and an empty block is not the same as an absent one.
    await postAssistantQuery({ question: 'Hello', calculation: {} })

    const body = JSON.parse(String(fetchMock.mock.calls[0]![1]?.body))
    expect(body.calculation).toBeUndefined()
  })

  it('sends supplied decimals as strings, untouched', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(jsonResponse(makeEmiResponse()))

    await postAssistantQuery({
      question: 'EMI',
      calculation: {
        principal: '500000.00',
        annual_rate_percent: '10.5',
        tenure_months: 60,
      },
    })

    const body = JSON.parse(String(fetchMock.mock.calls[0]![1]?.body))
    expect(body.calculation).toEqual({
      principal: '500000.00',
      annual_rate_percent: '10.5',
      tenure_months: 60,
    })
    expect(typeof body.calculation.principal).toBe('string')
  })

  describe('decoding', () => {
    it('keeps decimal fields as strings', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse(makeEmiResponse()))

      const response = await postAssistantQuery({ question: 'EMI' })

      expect(response.emi?.monthly_emi).toBe('10746.95')
      expect(typeof response.emi?.monthly_emi).toBe('string')
    })

    it('preserves a null comparison cell rather than coercing it', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        jsonResponse(makeComparisonResponse()),
      )

      const response = await postAssistantQuery({ question: 'Compare' })

      const row = response.comparison.find((item) => item.attribute === 'Minimum balance')
      const senior = row?.values.find((cell) => cell.product === 'Senior Savings')
      expect(senior?.value).toBeNull()
    })

    it('degrades an unrecognised status to failed, not completed', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        jsonResponse(makeAssistantResponse({ status: 'brand_new' as never })),
      )

      const response = await postAssistantQuery({ question: 'Hello' })

      expect(response.status).toBe('failed')
    })
  })
})
