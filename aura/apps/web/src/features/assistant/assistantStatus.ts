/**
 * Presentation metadata for `AssistantStatus`, mirroring `answerState.ts`.
 *
 * As there, the load-bearing property is `grounded`: whether the response
 * carries something the user can act on, or explains why it does not. Only
 * `completed` is grounded.
 */
import type { AnswerTone } from '@/features/answer/answerState'
import type { AssistantStatus, Intent } from '@/lib/api/assistantTypes'

export interface StatusPresentation {
  label: string
  description: string
  tone: AnswerTone
  grounded: boolean
}

export const STATUS_PRESENTATION: Record<AssistantStatus, StatusPresentation> = {
  completed: {
    label: 'Completed',
    description: 'The workflow ran and produced a result.',
    tone: 'verified',
    grounded: true,
  },
  needs_input: {
    label: 'More detail needed',
    description: 'This calculation needs values AUra will not assume.',
    tone: 'caution',
    grounded: false,
  },
  insufficient_evidence: {
    label: 'Not enough evidence',
    description:
      'AUra did not find source material strong enough to answer this. Nothing has been guessed.',
    tone: 'unavailable',
    grounded: false,
  },
  handoff: {
    label: 'Outside scope',
    description: 'This needs a channel that can see your account. AUra cannot.',
    tone: 'unavailable',
    grounded: false,
  },
  refused: {
    label: 'Not answered',
    description: 'This question falls outside what AUra will attempt.',
    tone: 'unavailable',
    grounded: false,
  },
  failed: {
    label: 'Could not complete',
    description: 'The workflow did not finish. Nothing partial is shown.',
    tone: 'unavailable',
    grounded: false,
  },
}

export function statusPresentation(status: AssistantStatus): StatusPresentation {
  return STATUS_PRESENTATION[status] ?? STATUS_PRESENTATION.failed
}

/** Human-readable workflow names, for the routing disclosure. */
export const INTENT_LABELS: Record<Intent, string> = {
  faq: 'General question',
  product_discovery: 'Product discovery',
  product_comparison: 'Product comparison',
  emi_calculation: 'EMI calculation',
  fd_calculation: 'Fixed deposit calculation',
  eligibility_documents: 'Eligibility and documents',
  official_link: 'Official page lookup',
  account_handoff: 'Account handoff',
  out_of_scope: 'Out of scope',
}

export function intentLabel(intent: Intent): string {
  return INTENT_LABELS[intent] ?? intent
}
