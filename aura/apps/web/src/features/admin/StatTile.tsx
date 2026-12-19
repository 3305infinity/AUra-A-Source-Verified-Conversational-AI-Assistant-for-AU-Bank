/**
 * One figure on the dashboard.
 *
 * Takes `string | number` rather than formatting internally: a count and a
 * timestamp want different treatment, and a tile that guessed which it had
 * would eventually guess wrong.
 */
export function StatTile({
  label,
  value,
  tone = 'plain',
  wide = false,
}: {
  label: string
  value: string | number
  /** `warn` is used only where a non-zero value needs an operator's attention. */
  tone?: 'plain' | 'warn'
  wide?: boolean
}) {
  return (
    <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
      <dt className="text-xs font-medium text-slate-600">{label}</dt>
      <dd
        className={[
          wide ? 'text-sm' : 'text-2xl',
          'font-semibold tabular-nums',
          tone === 'warn' ? 'text-amber-700' : 'text-slate-900',
        ].join(' ')}
      >
        {value}
      </dd>
    </div>
  )
}
