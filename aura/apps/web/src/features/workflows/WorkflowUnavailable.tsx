import { Construction } from 'lucide-react'

/**
 * The unavailable state for a workflow with no endpoint behind it.
 *
 * It names the missing route. A vague "coming soon" would leave a user
 * guessing whether they did something wrong, and would leave a developer
 * guessing what to build — this says exactly which endpoint would switch the
 * feature on.
 *
 * What it deliberately does not do is offer a client-side fallback. For the
 * calculators that would mean implementing loan arithmetic in the browser,
 * producing numbers with no server-side verification behind them. An empty
 * state is honest; a plausible wrong EMI figure is not.
 */
export function WorkflowUnavailable({
  title,
  description,
  missingEndpoint,
}: {
  title: string
  description: string
  missingEndpoint?: string
}) {
  return (
    <div className="rounded-xl border border-dashed border-hairline bg-surface-sunken p-5">
      <div className="flex items-start gap-3">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-accent-soft">
          <Construction className="h-4.5 w-4.5 text-accent-ink" aria-hidden="true" />
        </span>

        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-ink">{title}</h3>
            <span className="rounded-full bg-unavailable-soft px-2 py-0.5 text-[0.6875rem] font-medium text-ink-muted ring-1 ring-inset ring-ink/10">
              Not available yet
            </span>
          </div>

          <p className="mt-1.5 text-sm leading-6 text-ink-muted">{description}</p>

          <p className="mt-2.5 text-xs leading-5 text-ink-muted">
            This needs a backend endpoint that is not part of the API yet.
            {missingEndpoint && (
              <>
                {' '}
                AUra is waiting on <span className="font-mono text-ink">{missingEndpoint}</span>.
              </>
            )}{' '}
            Nothing is calculated in the browser, so no estimate is shown rather than an
            unverified one.
          </p>
        </div>
      </div>
    </div>
  )
}
