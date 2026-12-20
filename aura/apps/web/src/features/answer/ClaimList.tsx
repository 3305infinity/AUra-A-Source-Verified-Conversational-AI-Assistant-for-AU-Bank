import type { Claim } from '@/lib/api/types'

import { ClaimItem } from './ClaimItem'
import { groupCitations } from './groupCitations'

/**
 * Claims in order, with citation numbering running continuously across them.
 *
 * The running index matters: a reader scanning markers [1]…[5] expects them to
 * be unique within the answer. Numbering per-claim would produce three
 * different sources all labelled [1].
 */
export function ClaimList({ claims }: { claims: Claim[] }) {
  if (claims.length === 0) return null

  let cursor = 1

  return (
    <ul className="space-y-3">
      {claims.map((claim, index) => {
        const startIndex = cursor
        // Advance by what the claim will actually render, not by how many
        // chunks it cites: ClaimItem groups same-document-same-page citations
        // into one card, and counting ungrouped here would leave gaps in the
        // numbering the reader sees.
        cursor += groupCitations(claim.citations).length
        return (
          <ClaimItem
            key={`${startIndex}-${index}-${claim.text.slice(0, 24)}`}
            claim={claim}
            startIndex={startIndex}
          />
        )
      })}
    </ul>
  )
}
