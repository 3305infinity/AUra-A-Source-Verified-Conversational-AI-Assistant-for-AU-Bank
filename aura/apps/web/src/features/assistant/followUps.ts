import type { AssistantResponse } from '@/lib/api/assistantTypes'
import type { Language } from '@/lib/api/types'

/** A suggested next question, with why it is being offered. */
export interface FollowUp {
  /** The question text submitted verbatim through the normal chat flow. */
  question: string
  /** Short label explaining where this came from. Shown as a tooltip. */
  origin: string
  /**
   * The language to ask it in, when it is not the interface language.
   *
   * Only the welcome screen's example conversations set this. A follow-up
   * derived from the response is already in the language that response came
   * back in, so it has nothing to override.
   */
  language?: Language
}

const MAX_FOLLOW_UPS = 3

/**
 * Derive follow-up questions from what the backend actually returned.
 *
 * ## There is no follow-up contract
 *
 * `AssistantResponse` has no `suggested_questions` field — see
 * `apps/api/app/schemas/assistant.py`. Rather than invent one client-side,
 * every suggestion here is reconstructed from a field the response really
 * carries, and only when that field is non-empty:
 *
 *   - `answer.unanswered_aspects` — aspects the backend states it did *not*
 *     cover. Asking about them is the one follow-up guaranteed to be relevant
 *     and honest, because the API named the gap itself.
 *   - `answer.conflicts[].subject` — subjects where approved sources disagree.
 *   - `products` — product names the workflow itself identified.
 *
 * Nothing is suggested about a product, fee or policy the backend has not
 * mentioned in this very response. That rules out the failure mode the brief
 * warns against: chips implying AU Bank content is indexed when it is not. On
 * an abstention with no aspects, conflicts or products, this returns `[]` and
 * no chips render — which is the correct outcome, not a gap to fill.
 */
export function followUpsFor(response: AssistantResponse | null): FollowUp[] {
  if (!response) return []

  const suggestions: FollowUp[] = []
  const seen = new Set<string>()

  const add = (question: string, origin: string) => {
    const trimmed = question.trim()
    const key = trimmed.toLowerCase()
    if (!trimmed || seen.has(key)) return
    seen.add(key)
    suggestions.push({ question: trimmed, origin })
  }

  for (const aspect of response.answer?.unanswered_aspects ?? []) {
    add(`What about ${aspect}?`, 'The answer did not cover this aspect')
  }

  for (const conflict of response.answer?.conflicts ?? []) {
    add(`Why do the sources differ on ${conflict.subject}?`, 'Sources disagree on this')
  }

  // Only once a reference has been resolved: `referents` are the products the
  // backend carried in from earlier turns, so naming them cannot mislead.
  for (const product of response.products) {
    add(`Tell me about ${product}.`, 'Named in this answer')
  }

  return suggestions.slice(0, MAX_FOLLOW_UPS)
}
