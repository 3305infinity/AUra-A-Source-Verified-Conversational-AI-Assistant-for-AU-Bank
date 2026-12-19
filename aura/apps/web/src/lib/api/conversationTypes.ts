/**
 * Types for `/api/v1/conversations`.
 *
 * These mirror `apps/api/app/schemas/conversation.py` exactly, including what
 * is *absent*: there is no `owner_id` anywhere. The server derives the tenant
 * from the verified bearer token, and sending an owner field is a 422. A
 * client that could name its owner would be a client that could impersonate
 * one, so the field is missing here on purpose and should stay missing.
 *
 * Timestamps arrive as ISO 8601 strings and are kept as strings. Parsing them
 * to `Date` at the boundary would make equality and sorting depend on the
 * viewer's clock; the list is already ordered by the server.
 *
 * Monetary values inside `response` remain decimal **strings**. See
 * `assistantTypes.ts` — nothing in this app parses one to a number.
 */
import type { AssistantResponse, CalculationInputsWrite } from './assistantTypes'
import type { Language } from './types'

export type MessageRole = 'user' | 'assistant'

export interface ConversationSummary {
  id: string
  title: string
  /** ISO 8601. */
  created_at: string
  updated_at: string
  /** ISO 8601 when archived, `null` while the thread is live. */
  archived_at: string | null
  message_count: number
}

export interface ConversationPage {
  items: ConversationSummary[]
  total: number
  limit: number
  offset: number
}

/**
 * What the server found when it re-checked a stored turn's evidence.
 *
 * A stored answer asserts something about the corpus at the moment it was
 * written, and approval can be withdrawn afterwards. The server re-runs the
 * visibility rule at read time and reports the outcome here, so these four
 * cases have to render differently — a `withheld` turn must never be drawn
 * as an answer.
 */
export type EvidenceStatus =
  | 'not_applicable'
  | 'supported'
  | 'partially_withheld'
  | 'withheld'

export interface ConversationMessage {
  id: string
  role: MessageRole
  content: string
  created_at: string
  /** Which workflow ran, and how it ended. Both null on a user turn. */
  intent: string | null
  status: string | null
  /**
   * The full structured result as it was produced.
   *
   * Null on a user turn. Null on an assistant turn whose stored payload no
   * longer matches the current response shape — in which case `content` still
   * carries the prose, and the UI shows that rather than nothing. Null also
   * when `evidence_status` is `withheld`, where `content` carries the server's
   * notice instead.
   */
  response: AssistantResponse | null
  /** See {@link EvidenceStatus}. Absent on an older server: treated as `not_applicable`. */
  evidence_status: EvidenceStatus
  /** How many claims the re-check dropped. Shown, not hidden. */
  withheld_claims: number
}

export interface ConversationDetail {
  conversation: ConversationSummary
  messages: ConversationMessage[]
  total_messages: number
  limit: number
  offset: number
}

export interface MessageTurn {
  conversation: ConversationSummary
  user_message: ConversationMessage
  assistant_message: ConversationMessage
  /**
   * True when this submission matched a `client_message_id` already stored and
   * nothing new was written. Lets a successful retry be distinguished from a
   * fresh answer instead of appearing as a duplicate turn.
   */
  idempotent_replay: boolean
}

export interface MessageRequest {
  question: string
  language?: Language | null
  top_k?: number | null
  calculation?: CalculationInputsWrite | null
  /** Idempotency key. Client-chosen and opaque; never an identity claim. */
  client_message_id?: string | null
  /**
   * Ask for the retrieval diagnostics to be included — and therefore stored.
   * Without it a reopened thread loses the explanation of why its evidence
   * was or was not sufficient.
   */
  include_assessment?: boolean
}

export interface ListConversationsQuery {
  limit?: number
  offset?: number
  include_archived?: boolean
}
