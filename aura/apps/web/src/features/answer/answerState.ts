/**
 * Presentation metadata for each `AnswerState`.
 *
 * Kept in one table so that the visual language is decided once rather than
 * re-derived in every component. The distinction the whole UI rests on is
 * `grounded`: whether this state means "here is information backed by cited
 * evidence" or "here is why AUra is not telling you something".
 *
 * Only `answered` and `partial` are grounded. Everything else is a refusal,
 * and a refusal must never be styled like an answer.
 */
import type { AnswerState } from '@/lib/api/types'

export type AnswerTone = 'verified' | 'caution' | 'conflict' | 'unavailable'

export interface AnswerStatePresentation {
  /** Short status label shown on the badge. */
  label: string
  /** One line explaining what the state means, in the user's terms. */
  description: string
  tone: AnswerTone
  /**
   * True when the response carries information the user can act on.
   * False for every abstention and refusal.
   */
  grounded: boolean
}

export const ANSWER_STATE_PRESENTATION: Record<AnswerState, AnswerStatePresentation> = {
  answered: {
    label: 'Answered',
    description: 'Every statement below is supported by a cited source.',
    tone: 'verified',
    grounded: true,
  },
  partial: {
    label: 'Partial answer',
    description: 'Part of the question is answered. The rest was not found in the sources.',
    tone: 'caution',
    grounded: true,
  },
  insufficient_evidence: {
    label: 'Not enough evidence',
    description:
      'AUra did not find source material strong enough to answer this. Nothing has been guessed.',
    tone: 'unavailable',
    grounded: false,
  },
  conflicting_evidence: {
    label: 'Sources disagree',
    description:
      'More than one approved source answers this differently. Both are shown, unresolved.',
    tone: 'conflict',
    grounded: false,
  },
  out_of_scope: {
    label: 'Outside scope',
    description: 'This needs a channel that can see your account. AUra cannot.',
    tone: 'unavailable',
    grounded: false,
  },
  generation_failed: {
    label: 'Could not complete',
    description: 'AUra could not produce a verified answer for this question.',
    tone: 'unavailable',
    grounded: false,
  },
}

/** Tailwind classes per tone, so badges and panels stay consistent. */
export const TONE_CLASSES: Record<AnswerTone, { badge: string; panel: string; dot: string }> = {
  verified: {
    badge: 'bg-verified-soft text-verified ring-verified/20',
    panel: 'border-verified/20 bg-verified-soft',
    dot: 'bg-verified',
  },
  caution: {
    badge: 'bg-caution-soft text-caution ring-caution/20',
    panel: 'border-caution/20 bg-caution-soft',
    dot: 'bg-caution',
  },
  conflict: {
    badge: 'bg-conflict-soft text-conflict ring-conflict/20',
    panel: 'border-conflict/20 bg-conflict-soft',
    dot: 'bg-conflict',
  },
  unavailable: {
    badge: 'bg-unavailable-soft text-unavailable ring-ink/10',
    panel: 'border-hairline bg-unavailable-soft',
    dot: 'bg-ink-subtle',
  },
}

export function presentationFor(state: AnswerState): AnswerStatePresentation {
  return ANSWER_STATE_PRESENTATION[state] ?? ANSWER_STATE_PRESENTATION.generation_failed
}
