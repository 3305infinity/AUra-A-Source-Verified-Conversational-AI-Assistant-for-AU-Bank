import { Info } from 'lucide-react'

import { bcp47 } from '@/lib/bcp47'
import type { Language } from '@/lib/api/types'
import { partitionLimitations } from './diagnostics'

/**
 * Caveats the backend attached to this answer.
 *
 * These are not decoration. One of them ships on every response today —
 * "evidence sufficiency thresholds are uncalibrated structural defaults" —
 * and it is the honest counterweight to a confident-looking status badge.
 * Collapsing or suppressing these would undo that.
 *
 * `language` tags the list for assistive technology. These sentences are
 * AUra's own words, generated in the question's language, so they can be
 * mismatched with the interface language — someone reading an English UI who
 * asked in Hindi gets Hindi caveats. Without the tag a screen reader
 * pronounces Devanagari with an English voice, which is not "accented", it is
 * unintelligible. Deliberately *not* applied to the claims above: those are
 * quoted from documents whose language varies per chunk and is not reported
 * per claim, so tagging them would often be a confident lie.
 */
export function LimitationsNote({
  limitations,
  language,
}: {
  limitations: string[]
  language?: Language
}) {
  // Notes about threshold calibration and absent metadata columns are for
  // whoever runs AUra, and they arrive on nearly every answer. The reader
  // keeps everything else, including anything this does not recognise.
  const { shown, diagnostic } = partitionLimitations(limitations)
  if (shown.length === 0) {
    // Held, not displayed, and not discarded: an integrator debugging a
    // deployment can still read them off the element.
    return diagnostic.length > 0 ? (
      <span hidden data-aura-diagnostics={JSON.stringify(diagnostic)} />
    ) : null
  }

  return (
    <div
      className="flex items-start gap-2 rounded-lg border border-hairline bg-surface-sunken px-3 py-2.5"
      data-aura-diagnostics={diagnostic.length > 0 ? JSON.stringify(diagnostic) : undefined}
    >
      <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-subtle" aria-hidden="true" />
      <div className="min-w-0">
        <p className="text-xs font-medium text-ink-muted">Limitations</p>
        <ul className="mt-1 space-y-1" lang={language ? bcp47(language) : undefined}>
          {shown.map((limitation) => (
            <li key={limitation} className="text-xs leading-5 text-ink-muted">
              {limitation}
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}
