import { ArrowRight, Check } from 'lucide-react'

import { WorkflowUnavailable } from './WorkflowUnavailable'
import { WORKFLOWS } from './registry'

/**
 * The tools surface: what AUra can do, and what it cannot do yet.
 *
 * Both halves are rendered from the same registry, so a workflow cannot appear
 * as a live button unless an endpoint backs it. Today every entry is
 * available — the unavailable branch stays because it is the honest state for
 * the next workflow to be designed before it is built, not dead code.
 *
 * The calculators are driven through the chat rather than a separate form
 * here: `POST /api/v1/assistant/query` takes a calculation in the same call as
 * any other question, and when an input is missing it answers `needs_input`
 * and the conversation collects it inline.
 */
export function WorkflowsPanel({ onAsk }: { onAsk: (question: string) => void }) {
  const available = WORKFLOWS.filter((workflow) => workflow.availability === 'available')
  const pending = WORKFLOWS.filter((workflow) => workflow.availability === 'not_implemented')

  return (
    <div className="mx-auto w-full max-w-2xl space-y-7 px-4 py-8">
      <header>
        <h1 className="text-xl font-semibold tracking-tight text-ink">Tools</h1>
        <p className="mt-1.5 text-sm leading-6 text-ink-muted">
          What this deployment can answer, drawn from the endpoints the API actually exposes.
          Pick one to start a question.
        </p>
      </header>

      <section>
        <h2 className="text-xs font-medium uppercase tracking-wide text-ink-subtle">
          Available now
        </h2>
        <ul className="mt-3 space-y-2">
          {available.map((workflow) => (
            <li key={workflow.id}>
              <button
                type="button"
                onClick={() => workflow.sampleQuestion && onAsk(workflow.sampleQuestion)}
                disabled={!workflow.sampleQuestion}
                className="group flex w-full items-start gap-3 rounded-xl border border-hairline bg-white p-3.5 text-left transition-colors hover:border-brand-200 hover:bg-brand-50 disabled:cursor-default disabled:hover:border-hairline disabled:hover:bg-white"
              >
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-brand-50">
                  <workflow.icon className="h-4 w-4 text-brand-700" aria-hidden="true" />
                </span>

                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5 text-sm font-medium text-ink">
                    {workflow.label}
                    <Check className="h-3.5 w-3.5 text-verified" aria-hidden="true" />
                  </span>
                  <span className="mt-0.5 block text-xs leading-5 text-ink-muted">
                    {workflow.description}
                  </span>
                </span>

                {workflow.sampleQuestion && (
                  <ArrowRight
                    className="mt-1 h-4 w-4 shrink-0 text-ink-subtle transition-transform group-hover:translate-x-0.5 group-hover:text-brand-600"
                    aria-hidden="true"
                  />
                )}
              </button>
            </li>
          ))}
        </ul>
      </section>

      {pending.length > 0 && (
        <section>
          <h2 className="text-xs font-medium uppercase tracking-wide text-ink-subtle">
            Needs backend support
          </h2>
          <div className="mt-3 space-y-3">
            {pending.map((workflow) => (
              <WorkflowUnavailable
                key={workflow.id}
                title={workflow.label}
                description={workflow.description}
                missingEndpoint={workflow.missingEndpoint}
              />
            ))}
          </div>
        </section>
      )}

      <section className="rounded-xl border border-hairline bg-white p-4">
        <h2 className="text-sm font-medium text-ink">Account-specific requests</h2>
        <p className="mt-1.5 text-xs leading-5 text-ink-muted">
          Questions about your own balance, a card, or an application are routed to a handoff
          before any document is fetched. AUra has no access to account data and will not
          attempt an answer.
        </p>
      </section>
    </div>
  )
}
