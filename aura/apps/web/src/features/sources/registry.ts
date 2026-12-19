import type { AssistantResponse } from '@/lib/api/assistantTypes'
import type { Citation } from '@/lib/api/types'

/**
 * One distinct source behind an answer, with the claims that rest on it.
 *
 * `index` is display numbering only. The backend has no citation ordinal — it
 * attaches a `Citation` to each `Claim`, keyed by `chunk_id` — so the [1], [2]
 * markers a reader sees are assigned here. They are derived from the real
 * citation list and nothing else; no citation is created, merged across
 * documents, or renumbered between renders of the same answer.
 */
export interface SourceEntry {
  /** `chunk_id`. Stable within an answer, and the selection key. */
  key: string
  /** 1-based marker shown in chips and in the panel. */
  index: number
  citation: Citation
  /**
   * The claim sentences this source supports.
   *
   * The assistant endpoint returns no chunk text — `Evidence.content` exists
   * only on `POST /answers` with `include_evidence`, which the chat flow does
   * not call. So the panel quotes the *claims* the source was accepted for,
   * labelled as such, rather than presenting them as the document's own words.
   * Claims flagged `verbatim` are the ones the backend confirmed appear word
   * for word in the cited document.
   */
  citedBy: { text: string; verbatim: boolean }[]
}

/**
 * Collect the distinct sources an answer rests on, in first-citation order.
 *
 * De-duplication is by `chunk_id`: the same chunk cited by three claims is one
 * source numbered once, not three sources numbered [1] [2] [3]. The previous
 * inline-only numbering ran a cursor across claims and did exactly that, which
 * is survivable in a collapsed list but would make a sources panel list the
 * same document repeatedly.
 */
export function collectSources(response: AssistantResponse | null): SourceEntry[] {
  const claims = response?.answer?.claims ?? []
  const byKey = new Map<string, SourceEntry>()

  for (const claim of claims) {
    for (const citation of claim.citations) {
      const existing = byKey.get(citation.chunk_id)
      if (existing) {
        existing.citedBy.push({ text: claim.text, verbatim: claim.verbatim })
        continue
      }
      byKey.set(citation.chunk_id, {
        key: citation.chunk_id,
        index: byKey.size + 1,
        citation,
        citedBy: [{ text: claim.text, verbatim: claim.verbatim }],
      })
    }
  }

  return [...byKey.values()]
}

/**
 * Whether a URL is safe to turn into a clickable link.
 *
 * Source URLs originate in crawled documents, which the backend treats as
 * untrusted data throughout. A `javascript:` or `data:` URL reaching an
 * `href` would make that untrusted text executable in the reader's session,
 * so only http(s) is ever linked; anything else is shown as plain text.
 */
export function isSafeHttpUrl(url: string | null): url is string {
  if (!url) return false
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:'
  } catch {
    return false
  }
}
