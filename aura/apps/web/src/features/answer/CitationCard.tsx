import { Clock, ExternalLink, FileText, Hash, Layers } from 'lucide-react'

import { cn } from '@/lib/cn'
import { formatDate, hostnameOf } from '@/lib/format'
import type { Citation } from '@/lib/api/types'

import { MissingMetadata } from './MissingMetadata'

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
  className,
}: {
  citation: Citation
  /** 1-based marker matching the inline reference in the claim. */
  index: number
  className?: string
}) {
  const host = hostnameOf(citation.source_url)
  const effective = formatDate(citation.effective_date)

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
          <p className="text-sm font-medium leading-snug text-ink">
            {citation.document_title ?? (
              <span className="text-ink-subtle italic">Untitled document</span>
            )}
          </p>

          {/* --- link ------------------------------------------------------ */}
          {citation.source_url ? (
            <a
              href={citation.source_url}
              target="_blank"
              rel="noopener noreferrer nofollow"
              className="mt-1 inline-flex max-w-full items-center gap-1 text-xs font-medium text-brand-700 hover:text-brand-800 hover:underline"
            >
              <ExternalLink className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span className="truncate">{host ?? citation.source_url}</span>
            </a>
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
