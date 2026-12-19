import { useId, useState } from 'react'
import { ChevronDown, Search } from 'lucide-react'

import { cn } from '@/lib/cn'
import { fieldLabel } from '@/lib/format'
import type { EvidenceAssessment } from '@/lib/api/types'

/**
 * Why AUra was or was not able to answer, from the retrieval stage.
 *
 * Collapsed by default — it is diagnostic detail, not the answer — but always
 * present, because it is the only thing that distinguishes "no documents
 * matched" from "documents matched but were too weak". Those look identical in
 * the answer text and have completely different remedies.
 *
 * `thresholds_calibrated` is false in every build today. When it is false the
 * scores are shown with an explicit warning that they are uncalibrated
 * structural defaults, so a reader does not mistake `0.87` for a validated
 * confidence.
 */
export function RetrievalAssessment({ assessment }: { assessment: EvidenceAssessment }) {
  const [open, setOpen] = useState(false)
  const panelId = useId()

  return (
    <div className="border-t border-hairline pt-2.5">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        aria-controls={panelId}
        className="inline-flex items-center gap-1.5 text-xs font-medium text-ink-muted hover:text-brand-700"
      >
        <Search className="h-3.5 w-3.5" aria-hidden="true" />
        How this was retrieved
        <ChevronDown
          className={cn('h-3 w-3 transition-transform', open && 'rotate-180')}
          aria-hidden="true"
        />
      </button>

      {open && (
        <div id={panelId} className="mt-2 space-y-2 rounded-lg bg-surface-sunken p-3">
          <p className="text-xs leading-5 text-ink-muted">{assessment.explanation}</p>

          <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs sm:grid-cols-4">
            <Metric label="Evidence" value={assessment.strength} />
            <Metric label="Passages" value={String(assessment.result_count)} />
            <Metric label="Strong" value={String(assessment.strong_count)} />
            <Metric
              label="Abstained"
              value={assessment.should_abstain ? `yes — ${assessment.reason}` : 'no'}
            />
          </dl>

          {assessment.citation_gaps.length > 0 && (
            <p className="text-xs text-ink-muted">
              <span className="font-medium">Missing across these sources: </span>
              {assessment.citation_gaps.map(fieldLabel).join(', ')}
            </p>
          )}

          {!assessment.thresholds_calibrated && (
            <p className="rounded-md border border-caution/20 bg-caution-soft px-2.5 py-1.5 text-xs text-caution">
              Evidence thresholds are uncalibrated structural defaults. Treat these scores as
              diagnostics, not a measure of correctness.
            </p>
          )}
        </div>
      )}
    </div>
  )
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-ink-subtle">{label}</dt>
      <dd className="font-medium text-ink">{value}</dd>
    </div>
  )
}
