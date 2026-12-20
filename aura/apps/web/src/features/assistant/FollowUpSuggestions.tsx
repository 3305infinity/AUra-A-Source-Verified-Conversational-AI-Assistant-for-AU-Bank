import { CornerDownRight } from 'lucide-react'

import type { Language } from '@/lib/api/types'

import type { FollowUp } from './followUps'

/**
 * Suggested next questions beneath the most recent answer.
 *
 * Only rendered for the latest turn: chips under an answer five turns back
 * would submit a question whose context has long moved on. Each chip submits
 * its text through the ordinary chat flow, so conversation history — and
 * therefore pronoun resolution on the backend — is preserved exactly as if the
 * user had typed it.
 */
export function FollowUpSuggestions({
  followUps,
  onAsk,
  disabled = false,
  label,
}: {
  followUps: FollowUp[]
  onAsk: (question: string, language?: Language) => void
  disabled?: boolean
  label: string
}) {
  if (followUps.length === 0) return null

  return (
    <div className="mt-3">
      <p className="flex items-center gap-1.5 text-[0.6875rem] font-medium uppercase tracking-wide text-ink-subtle">
        <CornerDownRight className="h-3 w-3" aria-hidden="true" />
        {label}
      </p>
      <ul className="mt-1.5 flex flex-wrap gap-1.5">
        {followUps.map((followUp) => (
          <li key={followUp.question}>
            <button
              type="button"
              disabled={disabled}
              title={followUp.origin}
              onClick={() => onAsk(followUp.question, followUp.language)}
              className="rounded-full border border-hairline bg-white px-3 py-1.5 text-xs text-ink transition-colors hover:border-brand-300 hover:bg-brand-50 hover:text-brand-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {followUp.question}
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
