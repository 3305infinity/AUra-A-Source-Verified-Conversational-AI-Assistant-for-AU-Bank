import { Info } from 'lucide-react'

import type { ComparisonRow } from '@/lib/api/assistantTypes'

/**
 * A product comparison built from the backend's structured rows.
 *
 * This replaces the earlier client-side pivot over claim `aspect` values: the
 * backend now returns `comparison` directly, so the grid is the server's
 * structure rather than a shape the frontend guessed at.
 *
 * ## The null cell
 *
 * `value === null` means the retrieved documents did not state that attribute
 * for that product. The backend comment is explicit that it is **not** zero,
 * not "none", and not inherited from the neighbouring product. An empty table
 * cell would read as "no fee", so every absence is written out.
 */
export function ComparisonMatrix({ rows }: { rows: ComparisonRow[] }) {
  if (rows.length === 0) return null

  // Column order is taken from the first row and reused, so a product does not
  // move between columns when a later row lists it in a different order.
  const products = rows[0]?.values.map((cell) => cell.product) ?? []
  if (products.length === 0) return null

  return (
    <section className="overflow-hidden rounded-xl border border-hairline bg-white">
      <div className="flex items-start gap-2 border-b border-hairline px-4 py-2.5">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-subtle" aria-hidden="true" />
        <p className="text-xs leading-5 text-ink-muted">
          Compiled from retrieved documents. A blank is never assumed to mean zero — anything
          the sources did not state is marked.
        </p>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left text-sm">
          <caption className="sr-only">Product comparison by attribute</caption>
          <thead>
            <tr className="bg-surface-sunken">
              <th scope="col" className="px-4 py-2.5 text-xs font-semibold text-ink-muted">
                Attribute
              </th>
              {products.map((product) => (
                <th
                  key={product}
                  scope="col"
                  className="px-4 py-2.5 text-xs font-semibold text-ink"
                >
                  {product}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.attribute} className="border-t border-hairline align-top">
                <th
                  scope="row"
                  className="px-4 py-3 text-xs font-medium text-ink-muted"
                >
                  {row.attribute}
                </th>
                {products.map((product) => {
                  const cell = row.values.find((item) => item.product === product)
                  return (
                    <td key={product} className="px-4 py-3 text-sm text-ink">
                      {cell && cell.value !== null ? (
                        cell.value
                      ) : (
                        <span className="text-xs italic text-ink-subtle">
                          Not stated in sources
                        </span>
                      )}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
