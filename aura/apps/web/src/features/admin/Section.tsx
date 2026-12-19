/** A titled block on the dashboard, with an optional clarifying hint. */
import type { ReactNode } from 'react'

export function Section({
  title,
  hint,
  children,
}: {
  title: string
  /** One line explaining what the numbers below actually mean. These exist
   *  because almost every figure here has a near-neighbour it is easy to
   *  confuse it with — discovered/approved, crawled/indexed. */
  hint?: string
  children: ReactNode
}) {
  return (
    <section className="rounded-lg border border-slate-200 bg-white p-4">
      <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
      {hint && <p className="mb-3 mt-0.5 text-xs text-slate-500">{hint}</p>}
      {!hint && <div className="mb-3" />}
      {children}
    </section>
  )
}
