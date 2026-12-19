import { createContext, useContext } from 'react'

/**
 * How a claim's citation chips talk to the sources panel.
 *
 * This is a context rather than props threaded through `AnswerCard` ->
 * `ClaimList` -> `ClaimItem` because the widget shell and several tests render
 * those components with no panel at all. A `null` context is the supported
 * case: chips stay inert text and every existing caller keeps working
 * unchanged.
 */
export interface SourceSelection {
  /** Display number for a chunk, or null when it is not in the registry. */
  indexOf: (chunkId: string) => number | null
  /** Open this source in the panel. */
  select: (chunkId: string) => void
  /** Currently open source, for highlighting the chip that opened it. */
  selectedKey: string | null
}

export const SourceSelectionContext = createContext<SourceSelection | null>(null)

export function useSourceSelection(): SourceSelection | null {
  return useContext(SourceSelectionContext)
}
