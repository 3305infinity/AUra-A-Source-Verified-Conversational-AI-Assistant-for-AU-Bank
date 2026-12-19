/**
 * The crawl control-plane endpoints.
 *
 * Every call here is authenticated as an administrator. Administrator status
 * is decided by the server from `admin_subjects` in its own configuration —
 * there is no client-side admin flag, and nothing in this module can grant
 * access. A non-admin calling these gets a 403 from the API, which is where
 * the decision belongs.
 *
 * The decoders are deliberately shallow. These are operator read models whose
 * shape the server controls, and a drifted field should surface as a visibly
 * wrong number on a dashboard an engineer is reading, not as a thrown error
 * that hides the rest of the page.
 */
import { requestJson, type RequestOptions } from './client'
import type {
  AdminPage,
  ContentChange,
  CorpusOverview,
  DiscoveredUrl,
  InventoryQuery,
  RefreshAccepted,
  RefreshRun,
  RetryResult,
} from './adminTypes'

const BASE = '/v1/admin/crawl'

function query(params: Record<string, string | number | boolean | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) search.set(key, String(value))
  }
  const serialised = search.toString()
  return serialised ? `?${serialised}` : ''
}

/**
 * Identity decoder.
 *
 * `requestJson` requires one, and for these read models the server's shape is
 * the contract. Validating each numeric field here would duplicate the Pydantic
 * schema without catching anything a developer would not see immediately on
 * the dashboard itself.
 */
function asIs<T>(value: unknown): T {
  return value as T
}

/** Headline corpus and crawl status. Every field is a live database read. */
export function getCorpusOverview(options?: RequestOptions): Promise<CorpusOverview> {
  return requestJson(`${BASE}/overview`, { method: 'GET' }, asIs<CorpusOverview>, options)
}

/** One page of the URL inventory. Pagination is required, not optional. */
export function listInventory(
  params: InventoryQuery = {},
  options?: RequestOptions,
): Promise<AdminPage<DiscoveredUrl>> {
  return requestJson(
    `${BASE}/inventory${query({ ...params })}`,
    { method: 'GET' },
    asIs<AdminPage<DiscoveredUrl>>,
    options,
  )
}

export function getInventoryEntry(
  id: string,
  options?: RequestOptions,
): Promise<DiscoveredUrl> {
  return requestJson(
    `${BASE}/inventory/${encodeURIComponent(id)}`,
    { method: 'GET' },
    asIs<DiscoveredUrl>,
    options,
  )
}

export function listRefreshRuns(
  params: { limit?: number; offset?: number } = {},
  options?: RequestOptions,
): Promise<AdminPage<RefreshRun>> {
  return requestJson(
    `${BASE}/runs${query({ ...params })}`,
    { method: 'GET' },
    asIs<AdminPage<RefreshRun>>,
    options,
  )
}

export function getRefreshRun(id: string, options?: RequestOptions): Promise<RefreshRun> {
  return requestJson(
    `${BASE}/runs/${encodeURIComponent(id)}`,
    { method: 'GET' },
    asIs<RefreshRun>,
    options,
  )
}

export function listChanges(
  params: { limit?: number; offset?: number; source_id?: string } = {},
  options?: RequestOptions,
): Promise<AdminPage<ContentChange>> {
  return requestJson(
    `${BASE}/changes${query({ ...params })}`,
    { method: 'GET' },
    asIs<AdminPage<ContentChange>>,
    options,
  )
}

/**
 * Trigger a refresh.
 *
 * An empty `urlIds` is a full refresh. The response says whether the work was
 * actually dispatched — a broker that refused the message is reported as
 * `dispatched: false`, never as a started run.
 */
export function triggerRefresh(
  urlIds: string[] = [],
  discover = true,
  options?: RequestOptions,
): Promise<RefreshAccepted> {
  return requestJson(
    `${BASE}/refresh`,
    { method: 'POST', body: JSON.stringify({ url_ids: urlIds, discover }) },
    asIs<RefreshAccepted>,
    options,
  )
}

/**
 * Clear failure counters so repeatedly-failing URLs are attempted again.
 *
 * This fetches nothing by itself; it makes URLs eligible for the next refresh.
 */
export function retryFailures(
  urlIds: string[] = [],
  allFailed = false,
  options?: RequestOptions,
): Promise<RetryResult> {
  return requestJson(
    `${BASE}/retry`,
    { method: 'POST', body: JSON.stringify({ url_ids: urlIds, all_failed: allFailed }) },
    asIs<RetryResult>,
    options,
  )
}
