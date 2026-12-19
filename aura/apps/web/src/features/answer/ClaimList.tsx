import type { Claim } from '@/lib/api/types'

import { ClaimItem } from './ClaimItem'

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
        cursor += claim.citations.length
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
