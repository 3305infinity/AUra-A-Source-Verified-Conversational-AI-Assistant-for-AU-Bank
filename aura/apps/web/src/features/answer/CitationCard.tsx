import { Clock, ExternalLink, FileText, Hash, Layers } from 'lucide-react'

import { cn } from '@/lib/cn'
import { formatDate, hostnameOf } from '@/lib/format'
import type { Citation } from '@/lib/api/types'

import { MissingMetadata } from './MissingMetadata'
import { viewSourceUrl } from './groupCitations'

/**
 * One source behind one claim.
 *
 * Rules this component exists to enforce:
 *
 *   - **Never fabricate.** No field is constructed, defaulted or inferred. A
 *     document with no title shows "Untitled document" as an explicit
 *     statement of absence, not a guessed name.
 *   - **A link is only a link when there is a URL.** `source_url` is null for
 *     uploaded documents, so those render as plain text. Making the title
 *     clickable to nowhere would imply an official page exists.
 *   - **Effective date is never substituted.** The backend will not populate
 *     it from `retrieved_at`, because when a page was fetched says nothing
 *     about when its terms took effect — so neither does the UI.
 */
export function CitationCard({
  citation,
  index,
  chunkCount = 1,
  className,
}: {
  citation: Citation
  /** 1-based marker matching the inline reference in the claim. */
  index: number
  /**
   * How many retrieved chunks this one card stands for. Above one it is
   * stated rather than hidden: the reader is seeing fewer cards than there
   * was evidence, and that is worth saying plainly.
   */
  chunkCount?: number
  className?: string
}) {
  const host = hostnameOf(citation.source_url)
  const effective = formatDate(citation.effective_date)
  const viewUrl = viewSourceUrl(citation)

  return (
    <li
      className={cn(
        'rounded-lg border border-hairline bg-white p-3 transition-colors hover:border-brand-200',
        className,
      )}
    >
      <div className="flex items-start gap-2.5">
        <span
          className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-brand-50 text-[0.6875rem] font-semibold text-brand-700"
          aria-hidden="true"
        >
          {index}
        </span>

        <div className="min-w-0 flex-1">
          {/* --- title ----------------------------------------------------- */}
          {/* The document's own title when it has one. When it does not --
              which is currently every crawled PDF, since `document_title` is
              null across the corpus -- its filename, shown as a filename and
              not dressed up as a title. No title is composed from a slug: a
              tidied-up "consolidated-SOC-EN" reads as the document's real
              name, and this is a schedule of bank charges. With neither, the
              absence is stated. */}
          <p className="text-sm font-medium leading-snug text-ink">
            {citation.document_title ?? (
              citation.document_filename ? (
                <span className="font-mono text-xs text-ink">{citation.document_filename}</span>
              ) : (
                <span className="text-ink-subtle italic">Untitled document</span>
              )
            )}
          </p>

          {/* --- link ------------------------------------------------------ */}
          {citation.source_url && viewUrl ? (
            <a
              href={viewUrl}
              target="_blank"
              rel="noopener noreferrer nofollow"
              className="mt-1 inline-flex max-w-full items-center gap-1 text-xs font-medium text-brand-700 hover:text-brand-800 hover:underline"
            >
              <ExternalLink className="h-3 w-3 shrink-0" aria-hidden="true" />
              {/* Named by what it does. The host alone ("www.au.bank.in") told
                  the reader where the file lives, not that clicking opens the
                  document they are reading about, at the page it was cited
                  from. The host stays, after the label and quieter. */}
              <span className="shrink-0">View source</span>
              {citation.page_number !== null && (
                <span className="shrink-0 text-ink-muted">· page {citation.page_number}</span>
              )}
              {host && <span className="truncate text-ink-subtle">({host})</span>}
            </a>
          ) : citation.source_url ? (
            <p className="mt-1 inline-flex items-center gap-1 text-xs text-ink-subtle">
              <FileText className="h-3 w-3" aria-hidden="true" />
              Source link unavailable
            </p>
          ) : (
            <p className="mt-1 inline-flex items-center gap-1 text-xs text-ink-subtle">
              <FileText className="h-3 w-3" aria-hidden="true" />
              Uploaded document — no public link
            </p>
          )}

          {/* --- location + version + date --------------------------------- */}
          <dl className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-muted">
            {citation.section_title && (
              <div className="inline-flex items-center gap-1">
                <Layers className="h-3 w-3 text-ink-subtle" aria-hidden="true" />
                <dt className="sr-only">Section</dt>
                <dd>{citation.section_title}</dd>
              </div>
            )}
            {citation.page_number !== null && (
              <div className="inline-flex items-center gap-1">
                <Hash className="h-3 w-3 text-ink-subtle" aria-hidden="true" />
                <dt className="sr-only">Page</dt>
                <dd>Page {citation.page_number}</dd>
              </div>
            )}
            {chunkCount > 1 && (
              <div className="inline-flex items-center gap-1">
                <dt className="sr-only">Retrieved passages</dt>
                <dd>{chunkCount} passages</dd>
              </div>
            )}
            {citation.document_version !== null && (
              <div className="inline-flex items-center gap-1">
                <dt className="sr-only">Version</dt>
                <dd className="rounded bg-surface-sunken px-1.5 py-0.5">
                  v{citation.document_version}
                </dd>
              </div>
            )}
            <div className="inline-flex items-center gap-1">
              <Clock className="h-3 w-3 text-ink-subtle" aria-hidden="true" />
              <dt className="sr-only">Effective date</dt>
              <dd className={effective ? '' : 'text-ink-subtle italic'}>
                {effective ? `Effective ${effective}` : 'Effective date not stated'}
              </dd>
            </div>
          </dl>

          <MissingMetadata fields={citation.missing_fields} className="mt-2" />
        </div>
      </div>
    </li>
  )
}
