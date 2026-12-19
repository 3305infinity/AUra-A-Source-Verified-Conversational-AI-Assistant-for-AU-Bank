/**
 * Types for the crawl control plane.
 *
 * These mirror `app/schemas/crawl.py`. They are read models for an operator:
 * none of them carries page content, and none of them has a field that names
 * a tenant — the server reads that from the verified admin token, so there is
 * nothing here a browser could set to ask about somebody else's corpus.
 */

/** Whether a discovered URL is wanted in the knowledge base. */
export type UrlInclusion = 'pending' | 'included' | 'excluded'

/** What a discovered URL points at. */
export type UrlContentKind = 'html' | 'pdf' | 'other' | 'unknown'

/** Lifecycle of one batch refresh. `running` is not a success. */
export type RefreshRunStatus =
  | 'running'
  | 'succeeded'
  | 'partial'
  | 'failed'
  | 'interrupted'

export type RefreshTrigger =
  | 'scheduled'
  | 'manual_full'
  | 'manual_selected'
  | 'manual_retry'

export type ChangeCategory =
  | 'new_page'
  | 'removed_page'
  | 'redirect_changed'
  | 'rate_changed'
  | 'fee_changed'
  | 'eligibility_changed'
  | 'effective_date_changed'
  | 'table_changed'
  | 'editorial'

export type ChangeProcessingStatus = 'detected' | 'indexed' | 'failed'

/** One row of the URL inventory. */
export interface DiscoveredUrl {
  id: string
  original_url: string
  final_url: string | null
  canonical_url: string
  discovery_method: string
  discovered_from_url: string | null
  page_category: string | null
  content_kind: UrlContentKind
  inclusion: UrlInclusion
  inclusion_reason: string | null
  exclusion_class: string | null
  exclusion_reason: string | null
  priority: number
  http_status: number | null
  content_type: string | null
  content_hash: string | null
  first_discovered_at: string
  last_discovered_at: string
  last_crawl_attempt_at: string | null
  last_successful_crawl_at: string | null
  failure_reason: string | null
  failure_count: number
  /** Null until an administrator approves this URL as a source. */
  source_id: string | null
}

/** One batch refresh and the counts it actually observed. */
export interface RefreshRun {
  id: string
  trigger: RefreshTrigger
  status: RefreshRunStatus
  triggered_by: string | null
  started_at: string
  finished_at: string | null
  heartbeat_at: string
  urls_discovered: number
  urls_eligible: number
  urls_crawled: number
  urls_changed: number
  urls_unchanged: number
  urls_failed: number
  documents_indexed: number
  pdfs_discovered: number
  pdfs_indexed: number
  failure_summary: string | null
}

export interface ContentChange {
  id: string
  source_id: string
  refresh_run_id: string | null
  previous_version_id: string | null
  new_version_id: string | null
  category: ChangeCategory
  affects_retrieval: boolean
  processing_status: ChangeProcessingStatus
  detected_at: string
  details: Record<string, unknown>
}

/** The dashboard's headline figures. Every one is a live query. */
export interface CorpusOverview {
  discovered: number
  relevant: number
  excluded: number
  pending: number
  approved_sources: number
  awaiting_approval: number
  crawled: number
  indexed_documents: number
  pdfs_discovered: number
  pdfs_indexed: number
  failed: number
  last_successful_refresh_at: string | null
  next_scheduled_refresh_at: string | null
  refresh_interval_hours: number
  running_refresh: RefreshRun | null
  exclusion_breakdown: Record<string, number>
  category_breakdown: Record<string, number>
  /** HTTP status -> count over URLs that are currently failing. */
  failure_breakdown: Record<string, number>
  stale_sources: number
}

export interface AdminPage<T> {
  items: T[]
  total: number
  limit: number
  offset: number
}

export interface InventoryQuery {
  limit?: number
  offset?: number
  inclusion?: UrlInclusion
  category?: string
  content_kind?: UrlContentKind
  failed_only?: boolean
}

export interface RefreshAccepted {
  dispatched: boolean
  already_running: boolean
  running_run_id: string | null
  detail: string
}

export interface RetryResult {
  reset: number
  detail: string
}
