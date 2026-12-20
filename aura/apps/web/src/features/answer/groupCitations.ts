/**
 * One source, once.
 *
 * Retrieval works in chunks, and a fee table split across three chunks of the
 * same page cites that page three times. The answer view rendered one card per
 * `chunk_id`, so the reader saw the identical document and page listed over
 * and over and had no way to tell whether that meant three separate pieces of
 * evidence. It did not.
 *
 * Grouping happens here and only here, on the way to the screen. Nothing is
 * dropped: every `chunk_id` that went into a group is kept on it, so a reader
 * who wants the underlying evidence count still has it, and the response the
 * server sent is untouched.
 *
 * ## What counts as the same source
 *
 * The document *and* the page. Not the document alone: page 4 and page 11 of
 * a schedule of charges are different claims about different things, and
 * collapsing them would attach a figure to a page it does not appear on.
 *
 * Identity is `document_id` when the server supplied one, and the source URL
 * otherwise, because an uploaded document has no URL and a crawled one may
 * arrive before its document row is readable. A citation with neither is
 * never merged with anything -- it is its own group -- since the alternative
 * is merging two unrelated sources on the strength of both being anonymous.
 */
import type { Citation } from '@/lib/api/types'

export interface GroupedCitation {
  /** The first citation in the group, which supplies every displayed field. */
  citation: Citation
  /** Every chunk that cited this document and page, in arrival order. */
  chunkIds: string[]
}

function identity(citation: Citation): string | null {
  if (citation.document_id) return `doc:${citation.document_id}`
  if (citation.source_url) return `url:${citation.source_url}`
  return null
}

/**
 * Collapse citations that name the same document and page.
 *
 * Order is preserved: a group appears where its first member appeared, so the
 * numbering a reader sees still follows the order the server returned.
 */
export function groupCitations(citations: readonly Citation[]): GroupedCitation[] {
  const groups: GroupedCitation[] = []
  const byKey = new Map<string, GroupedCitation>()

  for (const citation of citations) {
    const id = identity(citation)
    // `page_number` is part of the key as itself, so two citations that both
    // lack a page group together while neither groups with page 4. `null` and
    // `4` are distinct keys rather than one being treated as "any page".
    const key = id === null ? null : `${id}#${citation.page_number ?? 'no-page'}`

    const existing = key === null ? undefined : byKey.get(key)
    if (existing) {
      existing.chunkIds.push(citation.chunk_id)
      continue
    }

    const group: GroupedCitation = { citation, chunkIds: [citation.chunk_id] }
    groups.push(group)
    if (key !== null) byKey.set(key, group)
  }

  return groups
}

/**
 * The URL to open a source at the page it was cited from.
 *
 * `#page=N` is the PDF open-parameter every major viewer honours. It is a
 * fragment, so it never reaches the bank's server and cannot turn a working
 * link into a 404: a viewer that ignores it simply opens page one.
 *
 * Added only for a PDF with a page number. A fragment on an HTML page would
 * be a guess at an anchor that may not exist, and this never guesses.
 */
export function viewSourceUrl(citation: Citation): string | null {
  const url = citation.source_url
  if (!url) return null

  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return null
  }
  if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null

  const isPdf = parsed.pathname.toLowerCase().endsWith('.pdf')
  if (!isPdf || citation.page_number === null) return url

  // An existing fragment is left alone rather than overwritten: it came from
  // the source and this has no grounds to replace it.
  if (parsed.hash) return url
  return `${url}#page=${citation.page_number}`
}
