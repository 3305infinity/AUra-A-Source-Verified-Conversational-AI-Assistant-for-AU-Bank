/**
 * A fake `/api/v1/conversations` for component tests.
 *
 * The app no longer makes one call per question: it lists threads on mount,
 * creates one on the first send, then posts into it. A blanket
 * `fetch.mockResolvedValue(...)` would answer all three with the same body and
 * prove nothing, so this routes by method and path the way the server does,
 * and keeps enough state that a reload returns what was stored.
 *
 * It is a test double, not a model of the backend. It enforces none of the
 * tenancy rules — those are tested where they are implemented, against the
 * real database, in `tests/security/test_conversation_security.py`.
 */
import { vi } from 'vitest'

import type {
  ConversationMessage,
  ConversationSummary,
} from '@/lib/api/conversationTypes'
import type { AssistantResponse } from '@/lib/api/assistantTypes'

export interface FakeThread {
  summary: ConversationSummary
  messages: ConversationMessage[]
}

export interface ConversationApiOptions {
  /** Threads the account already has. */
  existing?: FakeThread[]
  /**
   * The assistant response for the next submission, in order. The last one is
   * reused once the list runs out, so a test that only cares about the first
   * answer does not have to supply one per question.
   */
  answers?: AssistantResponse[]
  /** Status the *next* message submission fails with, if any. */
  failMessagesWith?: { status: number; body: unknown } | null
  /**
   * What the server stores for the user turn, given what was submitted.
   *
   * Defaults to storing the question verbatim. The real server does not
   * always do that: a message carrying an OTP, PIN, CVV or full card number
   * is stripped before it is written, so the stored turn reads `my OTP is
   * [redacted]`. Pass a transform to exercise that, without restating the
   * server's redaction rules here — the point under test is that the client
   * adopts whatever the server stored, whatever the rule was.
   */
  storeQuestionAs?: (question: string) => string
  /**
   * Corpus status served to the welcome screen and the sidebar.
   *
   * Defaults to a corpus that holds verified suggestions, because that is the
   * state most tests are about. Pass `{ state: 'awaiting_content',
   * suggestions: [] }` to exercise the empty knowledge base.
   *
   * The suggestions here stand in for ones the real backend *derived from
   * indexed headings and then verified through retrieval*. A test may use any
   * text; what it must not assume is that some particular question is always
   * on offer, because on a real corpus that depends on what was indexed.
   */
  corpus?: {
    state?: 'awaiting_content' | 'indexed_without_suggestions' | 'ready'
    suggestions?: {
      text: string
      label: string
      source_title?: string | null
      source_url?: string | null
    }[]
  }
}

/** Two chips, shaped exactly as `GET /api/v1/corpus/status` returns them. */
const DEFAULT_SUGGESTIONS = [
  {
    text: 'Tell me about Annual Fees.',
    label: 'Annual Fees',
    source_title: 'Schedule of Charges',
    source_url: 'https://www.au.bank.in/charges',
  },
  {
    text: 'Tell me about Eligibility.',
    label: 'Eligibility',
    source_title: 'Schedule of Charges',
    source_url: 'https://www.au.bank.in/charges',
  },
]

let counter = 0
function nextId(prefix: string): string {
  counter += 1
  return `${prefix}-${String(counter).padStart(4, '0')}`
}

export function makeSummary(overrides: Partial<ConversationSummary> = {}): ConversationSummary {
  const now = new Date('2026-12-18T10:00:00Z').toISOString()
  return {
    id: nextId('conv'),
    title: 'New conversation',
    created_at: now,
    updated_at: now,
    archived_at: null,
    message_count: 0,
    ...overrides,
  }
}

/**
 * The English `EVIDENCE_WITHDRAWN` message, copied from
 * `apps/api/app/services/answers/messages.py`.
 *
 * Duplicated rather than imported because this is a TypeScript test and that
 * is a Python table. If the two drift the contract tests catch it, not this —
 * what matters here is only that a withheld turn carries *a* notice and not
 * the answer it replaced.
 */
export const WITHDRAWN_NOTICE =
  'This earlier answer is no longer being shown. The documents it cited are ' +
  'not in the authorised corpus any more, so AUra cannot stand behind it. ' +
  'The question is kept here; the answer is not an AU Bank statement and ' +
  'should not be relied on.'

export function makeStoredTurn(
  question: string,
  response: AssistantResponse,
  at = '2026-12-18T10:00:01Z',
  /**
   * What the server's evidence re-check found. Defaults to the ordinary case
   * — a turn whose evidence is still authorised — so existing tests read the
   * same. Pass `'withheld'` with a null response to build the turn whose
   * sources have since left the corpus.
   */
  evidence: Pick<ConversationMessage, 'evidence_status' | 'withheld_claims'> = {
    evidence_status: 'supported',
    withheld_claims: 0,
  },
): ConversationMessage[] {
  return [
    {
      id: nextId('msg'),
      role: 'user',
      content: question,
      created_at: at,
      intent: null,
      status: null,
      response: null,
      evidence_status: 'not_applicable',
      withheld_claims: 0,
    },
    {
      id: nextId('msg'),
      role: 'assistant',
      // A withheld turn carries the server's notice, not the prose it is
      // withholding. `content` is what a client renders when `response` is
      // null, so leaving the old text here would hide the card and replay the
      // sentences anyway — which is the defect, in a smaller box. The server
      // substitutes it in `revalidate_messages`; this mirrors that.
      content:
        evidence.evidence_status === 'withheld' ? WITHDRAWN_NOTICE : response.message,
      created_at: at,
      intent: response.intent,
      status: evidence.evidence_status === 'withheld' ? 'withheld' : response.status,
      response: evidence.evidence_status === 'withheld' ? null : response,
      ...evidence,
    },
  ]
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

/**
 * Install the fake and return a handle to inspect what was asked of it.
 *
 * `calls` records `[method, path, body]` so a test can assert on the exact
 * request — that a retry reused its idempotency key, say, which is invisible
 * from the rendered output.
 */
export function mockConversationApi(options: ConversationApiOptions = {}) {
  const threads = new Map<string, FakeThread>()
  for (const thread of options.existing ?? []) {
    threads.set(thread.summary.id, {
      summary: { ...thread.summary, message_count: thread.messages.length },
      messages: [...thread.messages],
    })
  }

  const answers = [...(options.answers ?? [])]
  // `${threadId}:${clientMessageId}` -> the turn it produced, so a resent key
  // replays instead of storing a second answer, as the server does.
  const byKey = new Map<string, ConversationMessage[]>()
  // Lets a test observe the pending state, and lets Stop have something to
  // abort. Only message submissions are held — the list and create calls are
  // not what anybody is waiting on.
  let held: { promise: Promise<void>; release: () => void } | null = null
  let failMessagesWith = options.failMessagesWith ?? null
  let failCreateWith: { status: number; body: unknown } | null = null
  const calls: { method: string; path: string; body: Record<string, unknown> | null }[] = []

  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const path = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null
    calls.push({ method, path, body })

    const url = new URL(path, 'http://localhost')
    const segments = url.pathname.replace(/^\/api\/v1\/conversations\/?/, '').split('/')
    const id = segments[0] || null
    const isMessages = segments[1] === 'messages'

    // --- corpus status ----------------------------------------------------
    // Fired on mount by the welcome screen and the sidebar, before any
    // conversation call. Served here rather than in each test because every
    // rendered app makes it.
    if (url.pathname === '/api/v1/corpus/status') {
      const suggestions = options.corpus?.suggestions ?? DEFAULT_SUGGESTIONS
      return json({
        state: options.corpus?.state ?? (suggestions.length > 0 ? 'ready' : 'awaiting_content'),
        authorised_documents: suggestions.length > 0 ? 1 : 0,
        authorised_chunks: suggestions.length,
        provisional_documents: 0,
        provisional_chunks: 0,
        last_indexed_at: suggestions.length > 0 ? '2026-12-19T00:00:00Z' : null,
        approved_domains: ['www.au.bank.in'],
        suggestions,
      })
    }

    if (!url.pathname.startsWith('/api/v1/conversations')) {
      throw new Error(`unexpected request: ${method} ${path}`)
    }

    // --- list -------------------------------------------------------------
    if (method === 'GET' && !id) {
      const archived = url.searchParams.get('include_archived') === 'true'
      const items = [...threads.values()]
        .map((thread) => thread.summary)
        .filter((summary) => (summary.archived_at !== null) === archived)
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
      return json({ items, total: items.length, limit: 50, offset: 0 })
    }

    // --- create -----------------------------------------------------------
    if (method === 'POST' && !id) {
      if (failCreateWith) {
        const failure = failCreateWith
        failCreateWith = null
        return json(failure.body, failure.status)
      }
      const summary = makeSummary({ title: (body?.title as string) ?? 'New conversation' })
      threads.set(summary.id, { summary, messages: [] })
      return json(summary, 201)
    }

    const thread = id ? threads.get(id) : undefined
    if (!thread) return json({ error: { code: 'not_found', message: 'Not found.' } }, 404)

    // --- fetch one --------------------------------------------------------
    if (method === 'GET') {
      return json({
        conversation: thread.summary,
        messages: thread.messages,
        total_messages: thread.messages.length,
        limit: 200,
        offset: 0,
      })
    }

    // --- rename / archive -------------------------------------------------
    if (method === 'PATCH') {
      if (typeof body?.title === 'string') thread.summary.title = body.title
      if (typeof body?.archived === 'boolean') {
        thread.summary.archived_at = body.archived ? new Date().toISOString() : null
      }
      return json(thread.summary)
    }

    if (method === 'DELETE') {
      threads.delete(thread.summary.id)
      return new Response(null, { status: 204 })
    }

    // --- submit a question ------------------------------------------------
    if (method === 'POST' && isMessages) {
      if (held) {
        const gate = held
        await new Promise<void>((resolve, reject) => {
          const signal = init?.signal
          if (signal?.aborted) {
            reject(new DOMException('Aborted', 'AbortError'))
            return
          }
          signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), {
            once: true,
          })
          void gate.promise.then(resolve)
        })
      }

      if (failMessagesWith) {
        const failure = failMessagesWith
        // One failure, then back to normal, so a test can assert a retry
        // succeeds without reaching back in to reset anything.
        failMessagesWith = null
        return json(failure.body, failure.status)
      }

      const key = body?.client_message_id
        ? `${thread.summary.id}:${String(body.client_message_id)}`
        : null
      const replayed = key ? byKey.get(key) : undefined
      if (replayed) {
        return json(
          {
            conversation: thread.summary,
            user_message: replayed[0],
            assistant_message: replayed[1],
            idempotent_replay: true,
          },
          200,
        )
      }

      const response = answers.length > 1 ? answers.shift()! : answers[0]
      if (!response) throw new Error('mockConversationApi: no answer configured')

      const asked = String(body?.question ?? '')
      const stored = options.storeQuestionAs ? options.storeQuestionAs(asked) : asked
      const turn = makeStoredTurn(stored, response)
      if (key) byKey.set(key, turn)
      thread.messages.push(...turn)
      thread.summary.message_count = thread.messages.length
      thread.summary.updated_at = new Date().toISOString()
      if (thread.summary.title === 'New conversation') {
        thread.summary.title = stored.slice(0, 60)
      }
      return json(
        {
          conversation: thread.summary,
          user_message: turn[0],
          assistant_message: turn[1],
          idempotent_replay: false,
        },
        201,
      )
    }

    throw new Error(`unexpected request: ${method} ${path}`)
  })

  return {
    fetchMock,
    calls,
    threads,
    /** Make the next submission fail. */
    failNext(status: number, body: unknown) {
      failMessagesWith = { status, body }
    },
    /** Make the next thread creation fail. */
    failNextCreate(status: number, body: unknown) {
      failCreateWith = { status, body }
    },
    /** Hold every submission until the returned function is called. */
    holdMessages(): () => void {
      let release!: () => void
      const promise = new Promise<void>((resolve) => {
        release = resolve
      })
      held = { promise, release }
      return () => {
        held = null
        release()
      }
    },
  }
}
