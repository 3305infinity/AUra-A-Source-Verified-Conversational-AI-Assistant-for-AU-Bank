/**
 * The conversation endpoints.
 *
 * Kept apart from `endpoints.ts`, which wraps the stateless assistant calls.
 * These six are stateful and tenant-scoped, and the distinction is worth
 * seeing in the import: a component that reaches for `postConversationMessage`
 * is writing to someone's banking history, not asking a question.
 *
 * Every one of them is authenticated. None of them takes an owner — the server
 * reads the tenant from the verified token, which is why there is no parameter
 * here that could be used to ask for somebody else's thread.
 */
import { requestJson, type RequestOptions } from './client'
import {
  decodeConversationDetail,
  decodeConversationPage,
  decodeConversationSummary,
  decodeMessageTurn,
} from './decodeConversations'
import type {
  ConversationDetail,
  ConversationPage,
  ConversationSummary,
  ListConversationsQuery,
  MessageRequest,
  MessageTurn,
} from './conversationTypes'

const BASE = '/v1/conversations'

function query(params: Record<string, string | number | boolean | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) search.set(key, String(value))
  }
  const serialised = search.toString()
  return serialised ? `?${serialised}` : ''
}

/** Open a thread. A title is optional; the first question names an untitled one. */
export function createConversation(
  title?: string,
  options?: RequestOptions,
): Promise<ConversationSummary> {
  // An omitted title and an explicit `null` are the same to the server, but
  // `extra="forbid"` means an unexpected key is a 422 — so send nothing rather
  // than `{ title: undefined }`, which `JSON.stringify` would drop anyway.
  const body = title ? { title } : {}
  return requestJson(
    BASE,
    { method: 'POST', body: JSON.stringify(body) },
    decodeConversationSummary,
    options,
  )
}

export function listConversations(
  params: ListConversationsQuery = {},
  options?: RequestOptions,
): Promise<ConversationPage> {
  return requestJson(
    `${BASE}${query({ ...params })}`,
    { method: 'GET' },
    decodeConversationPage,
    options,
  )
}

export function getConversation(
  id: string,
  params: { limit?: number; offset?: number } = {},
  options?: RequestOptions,
): Promise<ConversationDetail> {
  return requestJson(
    `${BASE}/${encodeURIComponent(id)}${query({ ...params })}`,
    { method: 'GET' },
    decodeConversationDetail,
    options,
  )
}

/**
 * Rename, archive or restore. At least one field must be set — an empty patch
 * is a 409, because silently succeeding at doing nothing hides a client bug.
 */
export function updateConversation(
  id: string,
  changes: { title?: string; archived?: boolean },
  options?: RequestOptions,
): Promise<ConversationSummary> {
  return requestJson(
    `${BASE}/${encodeURIComponent(id)}`,
    { method: 'PATCH', body: JSON.stringify(changes) },
    decodeConversationSummary,
    options,
  )
}

/**
 * Permanent, and it takes every message with it.
 *
 * Archiving is what the UI offers by default; this is the "delete my history"
 * path and callers are expected to confirm before calling it.
 */
export function deleteConversation(id: string, options?: RequestOptions): Promise<void> {
  return requestJson(
    `${BASE}/${encodeURIComponent(id)}`,
    { method: 'DELETE' },
    // 204, so there is no body to decode.
    () => undefined,
    options,
  )
}

/**
 * Ask a question inside a thread, and store both turns.
 *
 * Supply `client_message_id` on anything that might be retried. The server
 * matches it and returns the turn it already stored, with
 * `idempotent_replay: true`, instead of asking the workflow twice.
 */
export function postConversationMessage(
  id: string,
  request: MessageRequest,
  options?: RequestOptions,
): Promise<MessageTurn> {
  const body: Record<string, unknown> = { question: request.question }
  if (request.language) body.language = request.language
  if (typeof request.top_k === 'number') body.top_k = request.top_k
  if (request.client_message_id) body.client_message_id = request.client_message_id
  if (request.include_assessment) body.include_assessment = true

  if (request.calculation) {
    const calculation: Record<string, unknown> = {}
    const { principal, annual_rate_percent, tenure_months, compounding } = request.calculation
    if (principal != null && principal !== '') calculation.principal = principal
    if (annual_rate_percent != null && annual_rate_percent !== '') {
      calculation.annual_rate_percent = annual_rate_percent
    }
    if (typeof tenure_months === 'number') calculation.tenure_months = tenure_months
    if (compounding) calculation.compounding = compounding
    if (Object.keys(calculation).length > 0) body.calculation = calculation
  }

  return requestJson(
    `${BASE}/${encodeURIComponent(id)}/messages`,
    { method: 'POST', body: JSON.stringify(body) },
    decodeMessageTurn,
    options,
  )
}
