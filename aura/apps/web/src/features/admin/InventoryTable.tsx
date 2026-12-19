/**
 * The paginated URL inventory.
 *
 * Pagination is mandatory: the inventory is thousands of rows and rendering it
 * whole would hang the operator's browser long before the API noticed.
 *
 * Only rows backed by an approved source can be selected for a targeted
 * refresh. A row without one cannot be crawled no matter what is clicked, and
 * offering the checkbox anyway would be an action that silently does nothing.
 */
import type { UrlInclusion } from '@/lib/api/adminTypes'
import { INVENTORY_PAGE_SIZE, type AdminCorpus } from './useAdminCorpus'

const INCLUSION_STYLE: Record<UrlInclusion, string> = {
  included: 'bg-emerald-100 text-emerald-800',
  excluded: 'bg-slate-200 text-slate-700',
  pending: 'bg-amber-100 text-amber-800',
}

function when(value: string | null): string {
  if (!value) return 'Never'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? 'Unknown' : parsed.toLocaleDateString()
}

export function InventoryTable({
  corpus,
  selected,
  onSelectionChange,
  onRefreshSelected,
}: {
  corpus: AdminCorpus
  selected: string[]
  onSelectionChange: (next: string[]) => void
  onRefreshSelected: () => void
}) {
  const { inventory, inventoryTotal, inventoryOffset, inventoryState, filters } = corpus
  const page = Math.floor(inventoryOffset / INVENTORY_PAGE_SIZE) + 1
  const pages = Math.max(1, Math.ceil(inventoryTotal / INVENTORY_PAGE_SIZE))

  const toggle = (id: string) => {
    onSelectionChange(
      selected.includes(id) ? selected.filter((value) => value !== id) : [...selected, id],
    )
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <label className="text-xs font-medium text-slate-600">
          Inclusion
          <select
            value={filters.inclusion ?? ''}
            onChange={(event) =>
              corpus.setFilters({
                ...filters,
                inclusion: (event.target.value || undefined) as UrlInclusion | undefined,
              })
            }
            className="ml-1 rounded border border-slate-300 px-2 py-1 text-sm"
          >
            <option value="">All</option>
            <option value="included">Relevant</option>
            <option value="excluded">Excluded</option>
            <option value="pending">Unclassified</option>
          </select>
        </label>

        <label className="flex items-center gap-1 text-xs font-medium text-slate-600">
          <input
            type="checkbox"
            checked={filters.failed_only ?? false}
            onChange={(event) =>
              corpus.setFilters({ ...filters, failed_only: event.target.checked || undefined })
            }
          />
          Failed only
        </label>

        <button
          type="button"
          onClick={onRefreshSelected}
          disabled={selected.length === 0 || corpus.actionPending}
          className="ml-auto rounded border border-slate-300 px-3 py-1 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          Refresh {selected.length} selected
        </button>
      </div>

      {inventoryState === 'loading' && <p className="text-sm text-slate-600">Loading inventory…</p>}
      {inventoryState === 'error' && (
        <p role="alert" className="text-sm text-red-700">
          {corpus.inventoryError}
        </p>
      )}

      {inventoryState === 'ready' && inventory.length === 0 && (
        <p className="text-sm text-slate-600">
          No URLs match these filters. Run a refresh to populate the inventory.
        </p>
      )}

      {inventory.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[52rem] text-left text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
                <th className="py-2 pr-2 font-medium">
                  <span className="sr-only">Select</span>
                </th>
                <th className="py-2 pr-3 font-medium">URL</th>
                <th className="py-2 pr-3 font-medium">Category</th>
                <th className="py-2 pr-3 font-medium">Status</th>
                <th className="py-2 pr-3 font-medium">HTTP</th>
                <th className="py-2 pr-3 font-medium">Last success</th>
                <th className="py-2 font-medium">Reason</th>
              </tr>
            </thead>
            <tbody>
              {inventory.map((row) => (
                <tr key={row.id} className="border-b border-slate-100 align-top">
                  <td className="py-2 pr-2">
                    <input
                      type="checkbox"
                      aria-label={`Select ${row.canonical_url}`}
                      checked={selected.includes(row.id)}
                      // Nothing without an approved source can be crawled.
                      disabled={row.source_id === null}
                      onChange={() => toggle(row.id)}
                    />
                  </td>
                  <td className="py-2 pr-3">
                    <span className="block max-w-sm truncate text-slate-800" title={row.canonical_url}>
                      {row.canonical_url}
                    </span>
                    <span className="text-xs text-slate-500">
                      {row.content_kind.toUpperCase()} · via {row.discovery_method}
                      {row.source_id === null && ' · not approved'}
                    </span>
                  </td>
                  <td className="py-2 pr-3 text-slate-600">{row.page_category ?? '—'}</td>
                  <td className="py-2 pr-3">
                    <span
                      className={`rounded px-1.5 py-0.5 text-xs font-medium ${INCLUSION_STYLE[row.inclusion]}`}
                    >
                      {row.inclusion}
                    </span>
                  </td>
                  <td className="py-2 pr-3 tabular-nums text-slate-700">
                    {row.http_status ?? '—'}
                  </td>
                  <td className="py-2 pr-3 whitespace-nowrap text-slate-600">
                    {when(row.last_successful_crawl_at)}
                  </td>
                  <td className="py-2 text-xs text-slate-600">
                    {row.failure_reason ?? row.exclusion_reason ?? row.inclusion_reason ?? '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="flex items-center justify-between text-sm">
        <span className="text-slate-600">
          {inventoryTotal} URL(s) · page {page} of {pages}
        </span>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() =>
              corpus.setInventoryOffset(Math.max(0, inventoryOffset - INVENTORY_PAGE_SIZE))
            }
            disabled={inventoryOffset === 0}
            className="rounded border border-slate-300 px-2 py-1 text-sm disabled:opacity-40"
          >
            Previous
          </button>
          <button
            type="button"
            onClick={() => corpus.setInventoryOffset(inventoryOffset + INVENTORY_PAGE_SIZE)}
            disabled={inventoryOffset + INVENTORY_PAGE_SIZE >= inventoryTotal}
            className="rounded border border-slate-300 px-2 py-1 text-sm disabled:opacity-40"
          >
            Next
          </button>
        </div>
      </div>
    </div>
  )
}
