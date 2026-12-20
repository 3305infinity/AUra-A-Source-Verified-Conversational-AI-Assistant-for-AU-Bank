import { Languages } from 'lucide-react'

import { languageLabel } from '@/lib/i18n'
import type { Language } from '@/lib/api/types'

/**
 * Shown when the answer did not come back in the language that was requested.
 *
 * This exists because claiming multilingual support the backend does not have
 * would be the most invisible lie in the product. The shipped `extractive`
 * provider quotes source documents verbatim, so a Hindi request against an
 * English corpus returns English text — correctly, and with no error. Without
 * this notice the user would simply see their language selection ignored.
 */
export function LanguageMismatchNotice({
  requested,
  received,
  quotesContradictLabel = false,
}: {
  requested: Language
  received: Language
  /**
   * The answer says it is in `received`, but its text is not written in that
   * script. See `answerScript.ts` -- the backend reports the language an
   * answer was composed for, not the script of the sentences it quoted.
   */
  quotesContradictLabel?: boolean
}) {
  // The label is accurate and matches the request: nothing to say.
  if (requested === received && !quotesContradictLabel) return null

  if (requested === received) {
    return (
      <div className="flex items-start gap-2 rounded-lg border border-hairline bg-surface-sunken px-3 py-2.5">
        <Languages className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-subtle" aria-hidden="true" />
        <p className="text-xs leading-5 text-ink-muted">
          This answer is labelled{' '}
          <span className="font-medium">{languageLabel(received)}</span>, but the statements
          below are quoted from documents published in English and are shown exactly as
          written. Nothing has been translated.
        </p>
      </div>
    )
  }

  return (
    <div className="flex items-start gap-2 rounded-lg border border-hairline bg-surface-sunken px-3 py-2.5">
      <Languages className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-subtle" aria-hidden="true" />
      <p className="text-xs leading-5 text-ink-muted">
        You asked for <span className="font-medium">{languageLabel(requested)}</span>, but this
        answer is in <span className="font-medium">{languageLabel(received)}</span> — it quotes
        the source documents as they were published. The interface stays in{' '}
        {languageLabel(requested)}.
      </p>
    </div>
  )
}
