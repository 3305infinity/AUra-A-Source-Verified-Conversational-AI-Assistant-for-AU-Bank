import { CornerDownRight, HelpCircle } from 'lucide-react'

import type { AssistantResponse } from '@/lib/api/assistantTypes'

/**
 * What the assistant understood a follow-up to be about.
 *
 * When a user types "what about its fees?", the backend resolves "it" from
 * earlier turns and retrieves for the resolved question. Showing that is not
 * decoration: an answer about credit card fees in reply to a pronoun is only
 * trustworthy if the reader can see which product was assumed. Hiding the
 * assumption makes a wrong guess indistinguishable from a right one, and the
 * user has no way to tell that re-asking with the product named would fix it.
 *
 * The unresolved case gets its own treatment for the same reason in reverse.
 * If nothing in the recent history could fill the reference, the question went
 * to retrieval bare and almost certainly abstained — and an abstention
 * rendered as "the documents do not cover this" would be a false explanation
 * of a true outcome. The honest message is that the reference itself was the
 * problem, with the fix stated.
 *
 * Renders nothing in the ordinary case, so a single-turn answer is not
 * cluttered with an explanation of something that did not happen.
 */
export function FollowUpContext({ response }: { response: AssistantResponse }) {
  if (response.unresolved_reference) {
    return (
      <div
        className="flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-[0.8125rem] leading-5 text-amber-900 ring-1 ring-inset ring-amber-200"
        data-testid="unresolved-reference"
      >
        <HelpCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <p>
          It was not clear what this question referred to, so no earlier topic was assumed. Try
          naming the product — for example &ldquo;what are the credit card fees?&rdquo;
        </p>
      </div>
    )
  }

  if (response.referents.length === 0) return null

  return (
    <div
      className="flex items-start gap-2 text-[0.8125rem] leading-5 text-ink-subtle"
      data-testid="resolved-reference"
    >
      <CornerDownRight className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <p>
        Answered as a follow-up about{' '}
        <span className="font-medium text-ink">{response.referents.join(' and ')}</span>, based on
        your earlier questions in this conversation.
      </p>
    </div>
  )
}
