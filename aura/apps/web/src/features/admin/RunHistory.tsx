/**
 * Recent batch refreshes and the changes they detected.
 *
 * The status badge is the point of this table. `running` and `interrupted` are
 * styled distinctly from `succeeded` precisely so an operator skimming the
 * page cannot read an unfinished run as a completed one.
 */
import type { ContentChange, RefreshRun, RefreshRunStatus } from '@/lib/api/adminTypes'
import type { LoadState } from './useAdminCorpus'

const STATUS_STYLE: Record<RefreshRunStatus, string> = {
  succeeded: 'bg-emerald-100 text-emerald-800',
  // Real work plus real failures. Deliberately not green.
  partial: 'bg-amber-100 text-amber-800',
  failed: 'bg-red-100 text-red-800',
  interrupted: 'bg-red-100 text-red-800',
  running: 'bg-sky-100 text-sky-800',
}

function when(value: string | null): string {
  if (!value) return '—'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? '—' : parsed.toLocaleString()
}

export function RunHistory({
  runs,
  state,
  changes,
}: {
  runs: RefreshRun[]
  state: LoadState
  changes: ContentChange[]
}) {
  if (state === 'loading') return <p className="text-sm text-slate-600">Loading run history…</p>
  if (state === 'error')
    return <p className="text-sm text-red-700">The run history could not be loaded.</p>
  if (runs.length === 0)
    return (
      <p className="text-sm text-slate-600">
        No refresh has run yet. Nothing has been crawled and nothing is claimed.
      </p>
    )

  return (
    <div className="space-y-4">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[46rem] text-left text-sm">
          <thead>
            <tr className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
              <th className="py-2 pr-3 font-medium">Started</th>
              <th className="py-2 pr-3 font-medium">Trigger</th>
              <th className="py-2 pr-3 font-medium">Status</th>
              <th className="py-2 pr-3 text-right font-medium">Eligible</th>
              <th className="py-2 pr-3 text-right font-medium">Crawled</th>
              <th className="py-2 pr-3 text-right font-medium">Changed</th>
              <th className="py-2 pr-3 text-right font-medium">Failed</th>
              <th className="py-2 pr-3 text-right font-medium">Indexed</th>
              <th className="py-2 font-medium">Failure summary</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr key={run.id} className="border-b border-slate-100 align-top">
                <td className="py-2 pr-3 whitespace-nowrap text-slate-700">
                  {when(run.started_at)}
                </td>
                <td className="py-2 pr-3 text-slate-600">{run.trigger.replace(/_/g, ' ')}</td>
                <td className="py-2 pr-3">
                  <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${STATUS_STYLE[run.status]}`}>
                    {run.status}
                  </span>
                </td>
                <td className="py-2 pr-3 text-right tabular-nums">{run.urls_eligible}</td>
                <td className="py-2 pr-3 text-right tabular-nums">{run.urls_crawled}</td>
                <td className="py-2 pr-3 text-right tabular-nums">{run.urls_changed}</td>
                <td className="py-2 pr-3 text-right tabular-nums">{run.urls_failed}</td>
                <td className="py-2 pr-3 text-right tabular-nums">{run.documents_indexed}</td>
                <td className="py-2 text-xs text-slate-600">{run.failure_summary ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {changes.length > 0 && (
        <div>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
            Recent content changes
          </h3>
          <ul className="space-y-1 text-sm">
            {changes.map((change) => (
              <li key={change.id} className="flex flex-wrap items-center gap-2 text-slate-700">
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs font-medium">
                  {change.category.replace(/_/g, ' ')}
                </span>
                <span className="text-xs text-slate-500">{when(change.detected_at)}</span>
                {change.affects_retrieval ? (
                  <span className="text-xs font-medium text-emerald-700">
                    serving in retrieval
                  </span>
                ) : (
                  <span className="text-xs text-slate-500">not serving</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
