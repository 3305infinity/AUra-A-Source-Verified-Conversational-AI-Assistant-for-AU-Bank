import { useEffect, useRef } from 'react'
import { BookOpen, Clock, ExternalLink, FileText, Hash, Layers, Quote, X } from 'lucide-react'

import { ClaimText } from '@/features/answer/ClaimText'
import { MissingMetadata } from '@/features/answer/MissingMetadata'
import { cn } from '@/lib/cn'
import { formatDate, hostnameOf } from '@/lib/format'

import { isSafeHttpUrl, type SourceEntry } from './registry'

/**
 * The right-hand sources column: every document behind the current answer.
 *
 * ## What this panel will not do
 *
 * It never fills a blank. Where the backend reports a field as absent — and
 * `Citation.missing_fields` names those explicitly — the panel prints
 * "Date not available" and similar, because a reader comparing a fee against
 * its effective date must be able to see that the date is unknown rather than
 * assume the one shown is current. In particular `retrieved_at` is never
 * presented as an "as on" date: when a page was fetched says nothing about
 * when its terms took effect.
 *
 * ## The missing contract, stated plainly
 *
 * `POST /assistant/query` returns citation *metadata* but no chunk text. The
 * verbatim source excerpt lives on `Evidence.content`, which only
 * `POST /answers` with `include_evidence: true` returns, and the chat flow
 * does not call that endpoint. So the "quoted evidence" section shows the
 * claims this source was accepted for, labelled as claims. Claims the backend
 * marked `verbatim` are flagged, since those do appear word for word in the
 * document — that flag is the strongest quotation guarantee the current API
 * offers.
 */
export function SourcesPanel({
  sources,
  selectedKey,
  onSelect,
  onClose,
  emptyHint,
}: {
  sources: SourceEntry[]
  selectedKey: string | null
  onSelect: (key: string) => void
  /** Provided on mobile, where the panel is a dismissible bottom sheet. */
  onClose?: () => void
  emptyHint?: string
}) {
  const selected = sources.find((entry) => entry.key === selectedKey) ?? sources[0] ?? null
  const detailRef = useRef<HTMLDivElement>(null)

  // Scroll the detail region back to the top when a different source is
  // picked. Without this, choosing [4] after scrolling through [1] leaves the
  // reader half way down a document they have not seen the title of.
  //
  // Assigning `scrollTop` rather than calling `scrollTo`: jsdom implements the
  // property but not the method, so the method form throws during tests on a
  // path that has nothing to do with what those tests assert.
  useEffect(() => {
    if (detailRef.current) detailRef.current.scrollTop = 0
  }, [selected?.key])

  return (
    <section
      aria-label="Sources"
      className="flex h-full min-h-0 flex-col border-l border-hairline bg-white"
    >
      <header className="flex items-center gap-2 border-b border-hairline px-4 py-3">
        <BookOpen className="h-4 w-4 text-brand-700" aria-hidden="true" />
        <h2 className="flex-1 text-sm font-semibold text-ink">
          Sources
          {sources.length > 0 && (
            <span className="ml-1.5 font-normal text-ink-subtle">({sources.length})</span>
          )}
        </h2>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close sources"
            className="rounded-lg p-1.5 text-ink-muted transition-colors hover:bg-brand-50 hover:text-brand-800"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
      </header>

      {sources.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center">
          <FileText className="h-7 w-7 text-ink-subtle" aria-hidden="true" />
          <p className="text-sm text-ink-muted">No sources yet</p>
          <p className="text-xs leading-5 text-ink-subtle">
            {emptyHint ??
              'Ask a question. Any document an answer relies on appears here, with its own link and dates.'}
          </p>
        </div>
      ) : (
        <>
          {/* --- source switcher ------------------------------------------
              A tab list, so selecting [2] from the panel behaves the same as
              clicking the [2] chip inside the answer. */}
          {sources.length > 1 && (
            <div
              role="tablist"
              aria-label="Select a source"
              className="flex flex-wrap gap-1.5 border-b border-hairline px-4 py-2.5"
            >
              {sources.map((entry) => {
                const active = entry.key === selected?.key
                return (
                  <button
                    key={entry.key}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => onSelect(entry.key)}
                    className={cn(
                      'rounded-md px-2 py-1 text-xs font-semibold transition-colors',
                      active
                        ? 'bg-brand-700 text-white'
                        : 'bg-brand-50 text-brand-700 hover:bg-brand-100',
                    )}
                  >
                    {entry.index}
                  </button>
                )
              })}
            </div>
          )}

          {selected && (
            <div ref={detailRef} className="min-h-0 flex-1 overflow-y-auto px-4 py-3.5">
              <SourceDetail entry={selected} />
            </div>
          )}
        </>
      )}
    </section>
  )
}

function SourceDetail({ entry }: { entry: SourceEntry }) {
  const { citation } = entry
  const effective = formatDate(citation.effective_date)
  // Two different facts, previously shown as one. `retrieved_at` is when the
  // *source page* was fetched, which an uploaded document never has;
  // `indexed_at` is when our copy was last written, which it always has.
  // Labelling the fetch time "Last indexed" meant every upload reported no
  // indexing date while the date it did have went unshown.
  const fetched = formatDate(citation.retrieved_at)
  const indexed = formatDate(citation.indexed_at)
  const host = hostnameOf(citation.source_url)
  const linkable = isSafeHttpUrl(citation.source_url)

  return (
    <article className="space-y-3.5">
      <div className="flex items-start gap-2.5">
        <span
          className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-brand-700 text-xs font-semibold text-white"
          aria-hidden="true"
        >
          {entry.index}
        </span>
        {/* A document with no title is not nameless -- it has a filename,
            which is a real stored value and the thing a reader would use to
            find it. Shown as a filename rather than promoted to a title, so
            the absence of a title stays visible instead of being papered
            over with something nobody wrote. */}
        <h3 className="min-w-0 flex-1 text-sm font-semibold leading-snug text-ink">
          {citation.document_title ?? (
            <span className="text-ink-subtle">
              {citation.document_filename ? (
                <>
                  <span className="italic">Untitled</span>{' '}
                  <span className="font-normal">— file {citation.document_filename}</span>
                </>
              ) : (
                <span className="italic">Untitled document</span>
              )}
            </span>
          )}
        </h3>
      </div>

      {/* --- open the real page ------------------------------------------
          Only ever the URL the backend stored for the cited document, and
          only when it is http(s). Never a composed or guessed address. */}
      {linkable ? (
        <a
          href={citation.source_url as string}
          target="_blank"
          rel="noopener noreferrer nofollow"
          className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-brand-200 bg-brand-50 px-2.5 py-1.5 text-xs font-medium text-brand-800 transition-colors hover:bg-brand-100"
        >
          <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span className="truncate">Open {host ?? 'source'}</span>
        </a>
      ) : (
        <p className="inline-flex items-center gap-1.5 text-xs text-ink-subtle">
          <FileText className="h-3.5 w-3.5" aria-hidden="true" />
          {citation.source_url
            ? 'Source address is not a web link'
            : 'Uploaded document — no public link'}
        </p>
      )}

      {/* --- metadata, absences included --------------------------------- */}
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-xs">
        <Row icon={Layers} label="Section">
          {citation.section_title ?? <Absent>Not stated</Absent>}
        </Row>
        <Row icon={Hash} label="Page">
          {citation.page_number !== null ? citation.page_number : <Absent>Not stated</Absent>}
        </Row>
        <Row icon={Clock} label="Effective date">
          {effective ?? <Absent>Date not available</Absent>}
        </Row>
        <Row icon={Clock} label="Source fetched">
          {fetched ?? <Absent>Not fetched from a web source</Absent>}
        </Row>
        <Row icon={Clock} label="Last indexed">
          {indexed ?? <Absent>Date not available</Absent>}
        </Row>
        <Row icon={FileText} label="Version">
          {citation.document_version !== null ? (
            `v${citation.document_version}`
          ) : (
            <Absent>Not stated</Absent>
          )}
        </Row>
      </dl>

      <MissingMetadata fields={citation.missing_fields} />

      {/* --- what rests on this source ----------------------------------- */}
      <div>
        <h4 className="flex items-center gap-1.5 text-xs font-semibold text-ink-muted">
          <Quote className="h-3.5 w-3.5" aria-hidden="true" />
          Statements citing this source
        </h4>
        <ul className="mt-1.5 space-y-1.5">
          {entry.citedBy.map((claim, position) => (
            <li
              key={`${position}-${claim.text.slice(0, 24)}`}
              className="rounded-lg border border-hairline bg-surface-sunken px-2.5 py-2 text-xs leading-5 text-ink"
            >
              <ClaimText text={claim.text} />
              <span
                className={cn(
                  'mt-1 block text-[0.6875rem]',
                  claim.verbatim ? 'text-verified' : 'text-ink-subtle',
                )}
              >
                {claim.verbatim
                  ? 'Appears word for word in this document'
                  : 'Supported by this document, not a direct quotation'}
              </span>
            </li>
          ))}
        </ul>
        <p className="mt-2 text-[0.6875rem] leading-4 text-ink-subtle">
          The chat API returns citation details, not the document&rsquo;s own text. Open the
          source above to read it in full.
        </p>
      </div>
    </article>
  )
}

function Row({
  icon: Icon,
  label,
  children,
}: {
  icon: typeof Clock
  label: string
  children: React.ReactNode
}) {
  return (
    <>
      <dt className="inline-flex items-center gap-1.5 text-ink-muted">
        <Icon className="h-3.5 w-3.5 text-ink-subtle" aria-hidden="true" />
        {label}
      </dt>
      <dd className="text-ink">{children}</dd>
    </>
  )
}

function Absent({ children }: { children: React.ReactNode }) {
  return <span className="italic text-ink-subtle">{children}</span>
}
