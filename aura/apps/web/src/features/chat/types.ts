import type { AssistantResponse, CalculationInputsWrite } from '@/lib/api/assistantTypes'
import type { EvidenceStatus } from '@/lib/api/conversationTypes'
import type { Language } from '@/lib/api/types'
import type { AuraApiError } from '@/lib/api/errors'

export interface UserMessage {
  id: string
  role: 'user'
  text: string
  at: number
}

export type AssistantStatus = 'pending' | 'complete' | 'error' | 'cancelled'

export interface AssistantMessage {
  id: string
  role: 'assistant'
  at: number
  status: AssistantStatus
  /** Present once the request completes. */
  response: AssistantResponse | null
  /**
   * The answer's prose, kept alongside the structured response.
   *
   * It is what gets rendered when `response` is null on a *completed* turn —
   * which happens when a stored payload was written by an older build whose
   * response shape has since changed. The thread stays readable instead of
   * showing an empty bubble where an answer used to be.
   */
  text: string
  /** Present when `status === 'error'`. Never stored server-side. */
  error: AuraApiError | null
  /** The language the user had selected when this was asked. */
  requestedLanguage: Language
  /** The question this replies to, so a retry can resend it. */
  question: string
  /**
   * Calculation inputs supplied for this turn, if any. Kept so a retry after a
   * network failure resends the values the user already typed instead of
   * dropping them back to `needs_input`.
   */
  calculation: CalculationInputsWrite | null
  /**
   * The idempotency key this turn was submitted under, or null once it has
   * been read back from the server.
   *
   * Retry resends the *same* key deliberately: if the original request did
   * reach the server and only the response was lost, the server returns the
   * turn it already stored instead of asking the workflow again and storing a
   * second answer to one question.
   */
  clientMessageId: string | null
  /**
   * What the server found when it re-checked this turn's evidence.
   *
   * A stored answer asserts something about the corpus as it was. The server
   * re-runs the visibility rule on every read, so an answer whose source has
   * since lost approval comes back `withheld` with no `response` — and must
   * be drawn as a withdrawn turn, not as an answer with nothing in it.
   *
   * Defaults to `not_applicable` on a turn that has not been through the
   * check, which is every optimistic placeholder.
   */
  evidenceStatus: EvidenceStatus
  /** How many claims the re-check dropped. Shown, never silently absorbed. */
  withheldClaims: number
}

export type ChatMessage = UserMessage | AssistantMessage

export interface Conversation {
  id: string
  title: string
  createdAt: number
  updatedAt: number
  /** Set once the thread has been archived. Archived threads are read-only. */
  archivedAt: number | null
  messages: ChatMessage[]
  /**
   * How many turns the server holds. Can exceed `messages.length` when only
   * the first page has been fetched, and is what the sidebar counts — an
   * unopened thread has a count but no loaded messages.
   */
  messageCount: number
}

export function isAssistantMessage(message: ChatMessage): message is AssistantMessage {
  return message.role === 'assistant'
}
