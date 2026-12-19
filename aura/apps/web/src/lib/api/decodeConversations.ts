/**
 * Decoders for `/api/v1/conversations`.
 *
 * Same rule as the other decoders: nothing is invented. A required field that
 * is missing throws, and the client turns that into a `malformed` error at the
 * boundary instead of letting `undefined` reach a component.
 *
 * One deliberate exception, and it is the interesting one. A stored assistant
 * payload can fail to decode — it was written by an older build whose response
 * shape has since changed. That must **not** fail the whole thread: the rest
 * of the history is still readable, and `content` still carries the prose the
 * user was shown. So `response` degrades to `null` for that one message and
 * the UI renders the plain text. Dropping the thread instead would turn a
 * cosmetic schema drift into data loss.
 */
import { decodeAssistantResponse } from './decodeAssistant'
import type {
  ConversationDetail,
  ConversationMessage,
  ConversationPage,
  ConversationSummary,
  EvidenceStatus,
  MessageRole,
  MessageTurn,
} from './conversationTypes'

type Obj = Record<string, unknown>

function asObject(value: unknown, what: string): Obj {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new Error(`${what}: expected an object`)
  }
  return value as Obj
}

function asArray(value: unknown, what: string): unknown[] {
  if (!Array.isArray(value)) throw new Error(`${what}: expected an array`)
  return value
}

function str(value: unknown, what: string): string {
  if (typeof value !== 'string') throw new Error(`${what}: expected a string`)
  return value
}

function strOrNull(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function int(value: unknown, what: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(`${what}: expected a number`)
  }
  return value
}

function role(value: unknown, what: string): MessageRole {
  if (value === 'user' || value === 'assistant') return value
  // Not widened to a string: the UI aligns and styles by role, and an
  // unrecognised one would silently render as somebody else's turn.
  throw new Error(`${what}: expected "user" or "assistant", got ${String(value)}`)
}

const EVIDENCE_STATUSES: readonly EvidenceStatus[] = [
  'not_applicable',
  'supported',
  'partially_withheld',
  'withheld',
]

/**
 * Unknown values fall back to `withheld`, not to `supported`.
 *
 * This is the one place in the decoders where an unrecognised value is not
 * treated as "carry on". A status this build does not know about was added by
 * a newer server to describe some *further* reason an answer cannot be stood
 * behind, and guessing "supported" would render exactly the card the server
 * was trying to stop. Withholding a turn we could have shown is the cheaper
 * mistake. A missing field is a different case — an older server that never
 * ran the check at all — and stays `not_applicable`.
 */
function evidenceStatus(value: unknown): EvidenceStatus {
  if (value === undefined || value === null) return 'not_applicable'
  return EVIDENCE_STATUSES.includes(value as EvidenceStatus)
    ? (value as EvidenceStatus)
    : 'withheld'
}

export function decodeConversationSummary(raw: unknown): ConversationSummary {
  const o = asObject(raw, 'conversation')
  return {
    id: str(o.id, 'conversation.id'),
    title: str(o.title, 'conversation.title'),
    created_at: str(o.created_at, 'conversation.created_at'),
    updated_at: str(o.updated_at, 'conversation.updated_at'),
    archived_at: strOrNull(o.archived_at),
    message_count: int(o.message_count, 'conversation.message_count'),
  }
}

export function decodeConversationPage(raw: unknown): ConversationPage {
  const o = asObject(raw, 'page')
  return {
    items: asArray(o.items, 'page.items').map(decodeConversationSummary),
    total: int(o.total, 'page.total'),
    limit: int(o.limit, 'page.limit'),
    offset: int(o.offset, 'page.offset'),
  }
}

export function decodeConversationMessage(raw: unknown): ConversationMessage {
  const o = asObject(raw, 'message')
  return {
    id: str(o.id, 'message.id'),
    role: role(o.role, 'message.role'),
    content: str(o.content, 'message.content'),
    created_at: str(o.created_at, 'message.created_at'),
    intent: strOrNull(o.intent),
    status: strOrNull(o.status),
    response: decodeStoredResponse(o.response),
    evidence_status: evidenceStatus(o.evidence_status),
    withheld_claims:
      typeof o.withheld_claims === 'number' && Number.isFinite(o.withheld_claims)
        ? o.withheld_claims
        : 0,
  }
}

/** See the module note: a payload from an older shape degrades, never throws. */
function decodeStoredResponse(raw: unknown): ConversationMessage['response'] {
  if (raw === null || raw === undefined) return null
  try {
    return decodeAssistantResponse(raw)
  } catch {
    return null
  }
}

export function decodeConversationDetail(raw: unknown): ConversationDetail {
  const o = asObject(raw, 'detail')
  return {
    conversation: decodeConversationSummary(o.conversation),
    messages: asArray(o.messages, 'detail.messages').map(decodeConversationMessage),
    total_messages: int(o.total_messages, 'detail.total_messages'),
    limit: int(o.limit, 'detail.limit'),
    offset: int(o.offset, 'detail.offset'),
  }
}

export function decodeMessageTurn(raw: unknown): MessageTurn {
  const o = asObject(raw, 'turn')
  return {
    conversation: decodeConversationSummary(o.conversation),
    user_message: decodeConversationMessage(o.user_message),
    assistant_message: decodeConversationMessage(o.assistant_message),
    idempotent_replay: o.idempotent_replay === true,
  }
}
