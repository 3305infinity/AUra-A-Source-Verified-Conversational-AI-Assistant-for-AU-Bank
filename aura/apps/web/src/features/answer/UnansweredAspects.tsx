import { CircleDashed } from 'lucide-react'

/**
 * What a PARTIAL answer did not establish.
 *
 * The backend populates this only from aspects it actually identified in the
 * question and failed to support; it is never filled in by inference. Giving
 * it a dedicated block — rather than a sentence appended to the answer text —
 * is what stops a partial answer from reading like a complete one.
 */
export function UnansweredAspects({ aspects }: { aspects: string[] }) {
  if (aspects.length === 0) return null

  return (
    <section className="rounded-lg border border-caution/20 bg-caution-soft p-3.5">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-caution">
        <CircleDashed className="h-4 w-4" aria-hidden="true" />
        Not answered from the sources
      </h3>
      <ul className="mt-2 space-y-1">
        {aspects.map((aspect) => (
          <li key={aspect} className="flex items-start gap-2 text-sm text-ink-muted">
            <span
              className="mt-2 h-1 w-1 shrink-0 rounded-full bg-caution"
              aria-hidden="true"
            />
            {aspect}
          </li>
        ))}
      </ul>
    </section>
  )
}
