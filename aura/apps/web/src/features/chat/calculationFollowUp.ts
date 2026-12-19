/**
 * Telling a calculation follow-up apart from the user asking twice.
 *
 * ## The transcript that looked duplicated
 *
 * Asking "Calculate the EMI for a loan" with no figures returns `needs_input`
 * and a form. Filling the form in is a second submission, by design — the
 * first exchange is already stored, and rewriting it in place would make the
 * live transcript disagree with the one a reload returns.
 *
 * But that second submission resends `target.question` verbatim, so the
 * stored thread is:
 *
 *     USER       Calculate the EMI for a loan
 *     ASSISTANT  To calculate this, the following is still needed: …
 *     USER       Calculate the EMI for a loan        <- reads as a duplicate
 *     ASSISTANT  On a principal of 5,000,000.00 at 10.5% …
 *
 * Nothing is duplicated: two submissions, two user rows, two answers, no
 * double request and no double render. What is wrong is the *second bubble*.
 * It claims the user typed the question again, and the three figures they
 * actually supplied appear in no user turn at all — they are visible only
 * inside the assistant's reply.
 *
 * ## What this fixes, and what it refuses to
 *
 * It reads the figures back out of the stored response and labels the bubble
 * with them. Nothing is composed, inferred or defaulted: the values come from
 * `calculation_inputs`, which is what the server recorded receiving. If the
 * server did not record a value, nothing is shown for it.
 *
 * It does not touch what is stored. `content` stays the question, because the
 * question is what was asked; the live view and the reloaded view read the
 * same rows and therefore agree.
 */
import type { CalculationInputs } from '@/lib/api/assistantTypes'

import { isAssistantMessage, type ChatMessage } from './types'

function hasSuppliedValues(inputs: CalculationInputs | null | undefined): boolean {
  if (!inputs) return false
  return (
    inputs.principal !== null ||
    inputs.annual_rate_percent !== null ||
    inputs.tenure_months !== null
  )
}

/**
 * The figures a user turn supplied, or null when it is an ordinary question.
 *
 * Both neighbours have to agree before a bubble is relabelled: the turn
 * *before* must be the prompt that asked for the figures, and the turn
 * *after* must be the answer that received them. Either alone is too loose —
 * a question that happened to carry its own numbers would otherwise be
 * relabelled as a follow-up to nothing.
 */
export function suppliedInputsFor(
  messages: ChatMessage[],
  index: number,
): CalculationInputs | null {
  const previous = messages[index - 1]
  const next = messages[index + 1]
  if (!previous || !next) return null
  if (!isAssistantMessage(previous) || !isAssistantMessage(next)) return null
  if (previous.response?.status !== 'needs_input') return null

  const inputs = next.response?.calculation_inputs ?? null
  return hasSuppliedValues(inputs) ? inputs : null
}
