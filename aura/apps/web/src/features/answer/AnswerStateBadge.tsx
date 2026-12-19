import { AlertTriangle, CheckCircle2, HelpCircle, Scale } from 'lucide-react'

import { cn } from '@/lib/cn'
import type { AnswerState } from '@/lib/api/types'

import { presentationFor, TONE_CLASSES, type AnswerTone } from './answerState'

const ICONS: Record<AnswerTone, typeof CheckCircle2> = {
  verified: CheckCircle2,
  caution: AlertTriangle,
  conflict: Scale,
  unavailable: HelpCircle,
}

/**
 * The status of an answer, always rendered — including for `answered`.
 *
 * Showing the badge only on failures would make the absence of a badge the
 * signal for success, which is exactly the kind of inference this interface
 * is built to avoid. The state is stated every time.
 */
export function AnswerStateBadge({
  state,
  className,
}: {
  state: AnswerState
  className?: string
}) {
  const presentation = presentationFor(state)
  const tone = TONE_CLASSES[presentation.tone]
  const Icon = ICONS[presentation.tone]

  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ring-1 ring-inset',
        tone.badge,
        className,
      )}
    >
      <Icon className="h-3.5 w-3.5" aria-hidden="true" />
      {presentation.label}
    </span>
  )
}
