/**
 * State for the crawl control plane.
 *
 * One hook owns every call the dashboard makes, for the same reason `useChat`
 * owns the conversation calls: a dashboard with six components each fetching
 * independently is a dashboard whose numbers disagree with each other.
 *
 * Nothing here is cached across mounts and nothing is defaulted to a plausible
 * number. Before the first response the figures are `null` and the UI says
 * "loading" — a zero would be indistinguishable from a real empty corpus.
 */
import { useCallback, useEffect, useRef, useState } from 'react'

import {
  getCorpusOverview,
  listChanges,
  listInventory,
  listRefreshRuns,
  retryFailures,
  triggerRefresh,
} from '@/lib/api/admin'
import type {
  ContentChange,
  CorpusOverview,
  DiscoveredUrl,
  InventoryQuery,
  RefreshRun,
} from '@/lib/api/adminTypes'
import { AuraApiError } from '@/lib/api/errors'

/** Narrow an unknown throw to the error type the rest of the app shows. */
function asApiError(error: unknown): AuraApiError {
  return error instanceof AuraApiError
    ? error
    : new AuraApiError('server', 'Something went wrong while talking to AUra.')
}

/** Rows per inventory page. The inventory is thousands of rows. */
export const INVENTORY_PAGE_SIZE = 25

export type LoadState = 'idle' | 'loading' | 'ready' | 'error'

export interface AdminCorpus {
  overview: CorpusOverview | null
  overviewState: LoadState
  overviewError: string | null

  inventory: DiscoveredUrl[]
  inventoryTotal: number
  inventoryOffset: number
  inventoryState: LoadState
  inventoryError: string | null
  filters: InventoryQuery
  setFilters: (next: InventoryQuery) => void
  setInventoryOffset: (next: number) => void

  runs: RefreshRun[]
  runsState: LoadState
  changes: ContentChange[]

  /** Null unless the last action produced something worth telling the operator. */
  actionNotice: string | null
  actionPending: boolean
  dismissNotice: () => void

  refreshAll: () => void
  startFullRefresh: () => void
  startSelectedRefresh: (urlIds: string[]) => void
  retryAllFailures: () => void
}

export function useAdminCorpus(): AdminCorpus {
  const [overview, setOverview] = useState<CorpusOverview | null>(null)
  const [overviewState, setOverviewState] = useState<LoadState>('idle')
  const [overviewError, setOverviewError] = useState<string | null>(null)

  const [inventory, setInventory] = useState<DiscoveredUrl[]>([])
  const [inventoryTotal, setInventoryTotal] = useState(0)
  const [inventoryOffset, setInventoryOffset] = useState(0)
  const [inventoryState, setInventoryState] = useState<LoadState>('idle')
  const [inventoryError, setInventoryError] = useState<string | null>(null)
  const [filters, setFiltersState] = useState<InventoryQuery>({})

  const [runs, setRuns] = useState<RefreshRun[]>([])
  const [runsState, setRunsState] = useState<LoadState>('idle')
  const [changes, setChanges] = useState<ContentChange[]>([])

  const [actionNotice, setActionNotice] = useState<string | null>(null)
  const [actionPending, setActionPending] = useState(false)

  // Guards against a slow response from a superseded request overwriting the
  // state of a newer one — the classic out-of-order fetch bug on a filterable
  // table.
  const inventoryRequest = useRef(0)

  const loadOverview = useCallback(async () => {
    setOverviewState('loading')
    setOverviewError(null)
    try {
      setOverview(await getCorpusOverview())
      setOverviewState('ready')
    } catch (error) {
      setOverviewError(asApiError(error).message)
      setOverviewState('error')
    }
  }, [])

  const loadInventory = useCallback(async () => {
    const ticket = ++inventoryRequest.current
    setInventoryState('loading')
    setInventoryError(null)
    try {
      const page = await listInventory({
        ...filters,
        limit: INVENTORY_PAGE_SIZE,
        offset: inventoryOffset,
      })
      if (ticket !== inventoryRequest.current) return
      setInventory(page.items)
      setInventoryTotal(page.total)
      setInventoryState('ready')
    } catch (error) {
      if (ticket !== inventoryRequest.current) return
      setInventoryError(asApiError(error).message)
      setInventoryState('error')
    }
  }, [filters, inventoryOffset])

  const loadRuns = useCallback(async () => {
    setRunsState('loading')
    try {
      const [runPage, changePage] = await Promise.all([
        listRefreshRuns({ limit: 10 }),
        listChanges({ limit: 10 }),
      ])
      setRuns(runPage.items)
      setChanges(changePage.items)
      setRunsState('ready')
    } catch {
      // The run history is supporting detail. Failing it should not blank the
      // headline figures, which come from a different request.
      setRunsState('error')
    }
  }, [])

  useEffect(() => {
    void loadOverview()
    void loadRuns()
  }, [loadOverview, loadRuns])

  useEffect(() => {
    void loadInventory()
  }, [loadInventory])

  const setFilters = useCallback((next: InventoryQuery) => {
    // A filter change invalidates the page number: page 4 of the old filter is
    // meaningless under the new one.
    setInventoryOffset(0)
    setFiltersState(next)
  }, [])

  const refreshAll = useCallback(() => {
    void loadOverview()
    void loadInventory()
    void loadRuns()
  }, [loadInventory, loadOverview, loadRuns])

  const runAction = useCallback(
    async (action: () => Promise<string>) => {
      setActionPending(true)
      try {
        setActionNotice(await action())
      } catch (error) {
        setActionNotice(asApiError(error).message)
      } finally {
        setActionPending(false)
      }
      // Always re-read: an action that was refused still changed what the
      // operator should be looking at.
      void loadOverview()
      void loadRuns()
    },
    [loadOverview, loadRuns],
  )

  const startFullRefresh = useCallback(() => {
    void runAction(async () => (await triggerRefresh([], true)).detail)
  }, [runAction])

  const startSelectedRefresh = useCallback(
    (urlIds: string[]) => {
      if (urlIds.length === 0) return
      void runAction(async () => (await triggerRefresh(urlIds, false)).detail)
    },
    [runAction],
  )

  const retryAllFailures = useCallback(() => {
    void runAction(async () => {
      const result = await retryFailures([], true)
      return result.detail
    })
  }, [runAction])

  return {
    overview,
    overviewState,
    overviewError,
    inventory,
    inventoryTotal,
    inventoryOffset,
    inventoryState,
    inventoryError,
    filters,
    setFilters,
    setInventoryOffset,
    runs,
    runsState,
    changes,
    actionNotice,
    actionPending,
    dismissNotice: () => setActionNotice(null),
    refreshAll,
    startFullRefresh,
    startSelectedRefresh,
    retryAllFailures,
  }
}
