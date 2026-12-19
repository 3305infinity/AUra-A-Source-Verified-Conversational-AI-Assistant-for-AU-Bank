/**
 * The conversation client and its decoders.
 *
 * The properties worth pinning here are the ones a component test cannot
 * see: exactly what goes on the wire, and what happens to a stored payload
 * that no longer matches the current response shape.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { makeAssistantResponse, makeEmiResponse } from '@/test/factories'

import { configureApiClient } from './client'
import {
  createConversation,
  deleteConversation,
  getConversation,
  listConversations,
  postConversationMessage,
  updateConversation,
} from './conversations'
import { decodeConversationMessage, decodeConversationPage } from './decodeConversations'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function summary(overrides: Record<string, unknown> = {}) {
  return {
    id: '7f1c3a2e-0000-4000-8000-000000000001',
    title: 'A thread',
    created_at: '2026-12-18T09:00:00Z',
    updated_at: '2026-12-18T09:05:00Z',
    archived_at: null,
    message_count: 2,
    ...overrides,
  }
}

/** `vi.spyOn(globalThis, 'fetch')`'s type is awkward to write by hand. */
function spyOnFetch() {
  return vi.spyOn(globalThis, 'fetch')
}

describe('conversation client', () => {
  let fetchMock: ReturnType<typeof spyOnFetch>

  beforeEach(() => {
    configureApiClient({
      baseUrl: '/api',
      timeoutMs: 2000,
      getToken: () => null,
      onUnauthenticated: null,
    })
    fetchMock = spyOnFetch()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  function lastBody() {
    return JSON.parse(String(fetchMock.mock.calls.at(-1)![1]?.body))
  }

  it('creates a thread with no owner field of any kind', async () => {
    fetchMock.mockResolvedValue(jsonResponse(summary(), 201))

    await createConversation('My thread')

    expect(fetchMock.mock.calls[0]![0]).toBe('/api/v1/conversations')
    // The server reads the tenant from the verified token. A body that could
    // name an owner would be a body that could impersonate one — and the
    // server answers 422 to any extra key, so this is also a correctness bug
    // waiting to happen, not only a security one.
    expect(lastBody()).toEqual({ title: 'My thread' })
  })

  it('sends an empty body rather than an explicit null title', async () => {
    fetchMock.mockResolvedValue(jsonResponse(summary(), 201))

    await createConversation()

    expect(lastBody()).toEqual({})
  })

  it('passes pagination and the archived filter as query parameters', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ items: [], total: 0, limit: 20, offset: 40 }),
    )

    await listConversations({ limit: 20, offset: 40, include_archived: true })

    expect(fetchMock.mock.calls[0]![0]).toBe(
      '/api/v1/conversations?limit=20&offset=40&include_archived=true',
    )
  })

  it('escapes the identifier it is given', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({
        conversation: summary(),
        messages: [],
        total_messages: 0,
        limit: 200,
        offset: 0,
      }),
    )

    await getConversation('../admin')

    expect(String(fetchMock.mock.calls[0]![0])).toBe('/api/v1/conversations/..%2Fadmin')
  })

  it('sends only the fields a patch changes', async () => {
    fetchMock.mockResolvedValue(jsonResponse(summary({ title: 'Renamed' })))

    await updateConversation('abc', { title: 'Renamed' })

    expect(lastBody()).toEqual({ title: 'Renamed' })
    expect(fetchMock.mock.calls[0]![1]?.method).toBe('PATCH')
  })

  it('handles the 204 a delete returns', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))

    await expect(deleteConversation('abc')).resolves.toBeUndefined()
  })

  it('carries the idempotency key and the assessment flag', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        {
          conversation: summary(),
          user_message: {
            id: 'm1',
            role: 'user',
            content: 'Q',
            created_at: '2026-12-18T09:00:00Z',
            intent: null,
            status: null,
            response: null,
          },
          assistant_message: {
            id: 'm2',
            role: 'assistant',
            content: 'A',
            created_at: '2026-12-18T09:00:01Z',
            intent: 'faq',
            status: 'completed',
            response: makeAssistantResponse(),
          },
          idempotent_replay: false,
        },
        201,
      ),
    )

    await postConversationMessage('abc', {
      question: 'Q',
      client_message_id: 'key-1',
      include_assessment: true,
    })

    expect(lastBody()).toEqual({
      question: 'Q',
      client_message_id: 'key-1',
      include_assessment: true,
    })
  })

  it('sends decimals as the strings it was given', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        {
          conversation: summary(),
          user_message: {
            id: 'm1',
            role: 'user',
            content: 'Q',
            created_at: '2026-12-18T09:00:00Z',
            intent: null,
            status: null,
            response: null,
          },
          assistant_message: {
            id: 'm2',
            role: 'assistant',
            content: 'A',
            created_at: '2026-12-18T09:00:01Z',
            intent: 'emi_calculation',
            status: 'completed',
            response: makeEmiResponse(),
          },
          idempotent_replay: false,
        },
        201,
      ),
    )

    const turn = await postConversationMessage('abc', {
      question: 'Calculate EMI',
      calculation: { principal: '500000.00', annual_rate_percent: '10.5', tenure_months: 60 },
    })

    expect(lastBody().calculation).toEqual({
      principal: '500000.00',
      annual_rate_percent: '10.5',
      tenure_months: 60,
    })
    // And back: the instalment is still a string, never a float.
    const emi = turn.assistant_message.response?.emi
    expect(typeof emi?.monthly_emi).toBe('string')
  })
})

describe('conversation decoders', () => {
  it('reads a page', () => {
    const page = decodeConversationPage({
      items: [summary()],
      total: 1,
      limit: 20,
      offset: 0,
    })

    expect(page.items[0]!.title).toBe('A thread')
    expect(page.items[0]!.archived_at).toBeNull()
  })

  it('throws when a required field is missing rather than inventing one', () => {
    expect(() => decodeConversationPage({ items: [{ id: 'x' }], total: 1, limit: 1, offset: 0 }))
      .toThrow(/conversation.title/)
  })

  it('refuses an unrecognised role', () => {
    // The transcript aligns and styles by role; an unknown one would quietly
    // render as somebody else's turn.
    expect(() =>
      decodeConversationMessage({
        id: 'm1',
        role: 'system',
        content: 'x',
        created_at: '2026-12-18T09:00:00Z',
        intent: null,
        status: null,
        response: null,
      }),
    ).toThrow(/expected "user" or "assistant"/)
  })

  it('degrades a stored payload it cannot read instead of losing the thread', () => {
    const message = decodeConversationMessage({
      id: 'm2',
      role: 'assistant',
      content: 'The annual fee is ₹199.',
      created_at: '2026-12-18T09:00:01Z',
      intent: 'faq',
      status: 'completed',
      // Written by an older build; the shape has moved on since.
      response: { message: 'from an older build' },
    })

    expect(message.response).toBeNull()
    // The prose is what the user was shown, and it survives.
    expect(message.content).toBe('The annual fee is ₹199.')
  })

  it('keeps a readable payload', () => {
    const message = decodeConversationMessage({
      id: 'm2',
      role: 'assistant',
      content: 'A',
      created_at: '2026-12-18T09:00:01Z',
      intent: 'emi_calculation',
      status: 'completed',
      response: makeEmiResponse(),
    })

    expect(message.response?.emi?.monthly_emi).toBe('10746.95')
  })

  describe('evidence status', () => {
    const base = {
      id: 'm3',
      role: 'assistant' as const,
      content: 'A',
      created_at: '2026-12-18T09:00:01Z',
      intent: 'faq',
      status: 'completed',
      response: null,
    }

    it('reads the four known statuses', () => {
      for (const status of [
        'not_applicable',
        'supported',
        'partially_withheld',
        'withheld',
      ] as const) {
        expect(
          decodeConversationMessage({ ...base, evidence_status: status }).evidence_status,
        ).toBe(status)
      }
    })

    it('treats a missing field as not_applicable', () => {
      // An older server that never ran the check. Nothing is known to be
      // wrong with the turn, so nothing is claimed about it.
      expect(decodeConversationMessage(base).evidence_status).toBe('not_applicable')
      expect(decodeConversationMessage(base).withheld_claims).toBe(0)
    })

    it('falls back to withheld on a status it does not recognise', () => {
      // The one place a decoder does not treat an unknown value as "carry
      // on". A status this build has never heard of was added by a newer
      // server to describe some further reason an answer cannot be stood
      // behind; guessing `supported` would render exactly the card the
      // server was trying to stop. Withholding one we could have shown is
      // the cheaper mistake.
      expect(
        decodeConversationMessage({ ...base, evidence_status: 'superseded' }).evidence_status,
      ).toBe('withheld')
      expect(
        decodeConversationMessage({ ...base, evidence_status: 7 }).evidence_status,
      ).toBe('withheld')
    })

    it('ignores a non-numeric withheld count rather than throwing', () => {
      expect(
        decodeConversationMessage({ ...base, withheld_claims: 'two' }).withheld_claims,
      ).toBe(0)
      expect(
        decodeConversationMessage({ ...base, withheld_claims: 3 }).withheld_claims,
      ).toBe(3)
    })
  })
})
