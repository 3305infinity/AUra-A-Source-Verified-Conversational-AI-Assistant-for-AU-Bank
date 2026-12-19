import { Scale } from 'lucide-react'

import type { Conflict } from '@/lib/api/types'

import { ClaimList } from './ClaimList'

/**
 * Approved sources that disagree — shown, not resolved.
 *
 * The critical rule, inherited from the backend schema: when
 * `date_separated` is true the competing claims carry different effective
 * dates, and **the later one is not assumed to win**. Which version applies is
 * a policy question about the product, not something a ranking function can
 * decide. So this panel presents both sides at equal visual weight and says
 * explicitly that the reader has to choose — it never sorts by date, never
 * marks one "current", and never hides the loser.
 */
export function ConflictPanel({ conflicts }: { conflicts: Conflict[] }) {
  if (conflicts.length === 0) return null

  return (
    <section className="rounded-lg border border-conflict/20 bg-conflict-soft p-3.5">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-conflict">
        <Scale className="h-4 w-4" aria-hidden="true" />
        {/* Worded differently from the status badge above, which already says
            "Sources disagree" — two identical headings read as a duplicate. */}
        {conflicts.length === 1
          ? 'Where the sources differ'
          : `${conflicts.length} points of disagreement`}
      </h3>

      <div className="mt-3 space-y-4">
        {conflicts.map((conflict, index) => (
          <article key={`${conflict.subject}-${index}`}>
            <p className="text-sm font-medium text-ink">{conflict.subject}</p>
            <p className="mt-0.5 text-xs text-ink-muted">{conflict.explanation}</p>

            {conflict.date_separated && (
              <p className="mt-2 rounded-md border border-caution/20 bg-caution-soft px-2.5 py-1.5 text-xs text-caution">
                These sources carry different effective dates. AUra does not assume the later
                one applies — confirm which version is current with the bank.
              </p>
            )}

            <div className="mt-2.5 rounded-md bg-white/70 p-3">
              <ClaimList claims={conflict.claims} />
            </div>
          </article>
        ))}
      </div>
    </section>
  )
}
