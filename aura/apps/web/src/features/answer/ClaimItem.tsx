import { useId, useState } from 'react'
import { ChevronDown, Quote } from 'lucide-react'

import { cn } from '@/lib/cn'
import { useSourceSelection } from '@/features/sources/context'
import type { Claim } from '@/lib/api/types'

import { CitationCard } from './CitationCard'
import { groupCitations } from './groupCitations'
import { ClaimText } from './ClaimText'

/**
 * One claim with its own citations.
 *
 * The backend shapes the response this way specifically so citations can sit
 * next to individual statements rather than in a bibliography at the bottom —
 * so this is the unit the UI renders, not the answer paragraph.
 *
 * `verbatim` is surfaced because it changes what the text *is*. The shipped
 * `extractive` provider quotes source documents word for word; a future
 * paraphrasing provider would not, and a user deciding whether to rely on a
 * fee figure should be able to tell the difference.
 *
 * A claim with zero citations renders with an explicit "no source attached"
 * marker rather than silently looking like the cited ones. The backend should
 * not emit one, and if it does the UI must not conceal it.
 *
 * `continues_in_source` is surfaced for the same reason. A quoted sentence
 * can span a chunk boundary, so the half that was retrieved ends mid-phrase —
 * "…requires the applicant to" is a real example from the demo. The indicator
 * says the sentence continues; it does not finish it. Finishing it would mean
 * putting generated text under a citation.
 *
 * `continues_from_source` is the same injury at the other end — "nk waives the
 * annual maintenance charge…" is the back half of "Example Bank waives…" — and
 * gets a leading marker for the same reason.
 */
export function ClaimItem({ claim, startIndex }: { claim: Claim; startIndex: number }) {
  const [open, setOpen] = useState(false)
  const panelId = useId()
  // Grouped before anything is counted or numbered, so a page cited by three
  // chunks is one source everywhere on screen: in the "3 sources" summary, in
  // the markers, and in the expanded list.
  const groups = groupCitations(claim.citations)
  const count = groups.length
  // Null wherever there is no sources panel — the widget shell, and component
  // tests that render an answer on its own. Those keep the inline disclosure.
  const sources = useSourceSelection()

  return (
    <li className="group">
      <div className="flex items-start gap-2">
        <span
          className="mt-[0.4375rem] h-1.5 w-1.5 shrink-0 rounded-full bg-brand-300"
          aria-hidden="true"
        />

        <div className="min-w-0 flex-1">
          {claim.aspect && (
            <p className="mb-0.5 text-[0.6875rem] font-semibold uppercase tracking-wide text-brand-600">
              {claim.aspect}
            </p>
          )}

          <div className="text-[0.9375rem] leading-7 text-ink">
            {claim.verbatim && (
              <Quote
                className="mr-1 inline h-3.5 w-3.5 -translate-y-0.5 text-ink-subtle"
                aria-label="Quoted verbatim from the source"
              />
            )}
            {claim.continues_from_source && (
              /* An ellipsis, not a sentence. This used to read "[the source
                 sentence starts earlier…]" in full, which on an answer whose
                 every claim spans a chunk boundary put a line of English
                 bracket-text above and below each one and buried the actual
                 banking content. The fact is unchanged and still reaches a
                 screen reader and the tooltip; it just stops shouting. */
              <span
                className="mr-1 text-[0.75rem] font-medium text-ink-subtle"
                data-testid="claim-continues-from"
                title="The quoted sentence spans a chunk boundary; its beginning is not in the retrieved text."
              >
                <span aria-hidden="true">…</span>
                <span className="sr-only">The source sentence starts earlier.</span>
              </span>
            )}
            <ClaimText text={claim.text} />
            {claim.continues_in_source && (
              <span
                className="ml-1 text-[0.75rem] font-medium text-ink-subtle"
                data-testid="claim-continues"
                title="The quoted sentence spans a chunk boundary; only the retrieved part is shown."
              >
                <span aria-hidden="true">…</span>
                <span className="sr-only">The sentence continues in the source.</span>
              </span>
            )}
          </div>

          {/* Numbers and dates the backend confirmed present in a cited chunk
              before accepting the claim. Showing them makes the verification
              visible instead of implied. */}
          {claim.facts.length > 0 && (
            <ul className="mt-1.5 flex flex-wrap gap-1.5">
              {claim.facts.map((fact) => (
                <li
                  key={fact}
                  className="rounded border border-verified/20 bg-verified-soft px-1.5 py-0.5 text-[0.6875rem] font-medium text-verified"
                  title="Verified present in the cited source"
                >
                  {fact}
                </li>
              ))}
            </ul>
          )}

          {count > 0 && sources ? (
            /* --- panel mode ------------------------------------------------
               Each marker is its own control that opens that source in the
               sources panel. The numbers come from the panel's registry, which
               de-duplicates by chunk, so one document cited twice is [2] both
               times rather than [2] and [3]. */
            <ul className="mt-1.5 flex flex-wrap items-center gap-1">
              {groups.map(({ citation }) => {
                const index = sources.indexOf(citation.chunk_id)
                if (index === null) return null
                const active = sources.selectedKey === citation.chunk_id
                return (
                  <li key={citation.chunk_id}>
                    <button
                      type="button"
                      onClick={() => sources.select(citation.chunk_id)}
                      aria-pressed={active}
                      aria-label={`Show source ${index}${
                        citation.document_title ? `: ${citation.document_title}` : ''
                      }`}
                      className={cn(
                        'rounded px-1.5 py-0.5 text-[0.6875rem] font-semibold transition-colors',
                        active
                          ? 'bg-brand-700 text-white'
                          : 'bg-brand-50 text-brand-700 hover:bg-brand-100',
                      )}
                    >
                      [{index}]
                    </button>
                  </li>
                )
              })}
              <li className="text-[0.6875rem] text-ink-subtle">
                {count === 1 ? '1 source' : `${count} sources`}
              </li>
            </ul>
          ) : count > 0 ? (
            <>
              <button
                type="button"
                onClick={() => setOpen((value) => !value)}
                aria-expanded={open}
                aria-controls={panelId}
                className="mt-1.5 inline-flex items-center gap-1 text-xs font-medium text-brand-700 hover:text-brand-800"
              >
                <span className="inline-flex gap-0.5" aria-hidden="true">
                  {groups.map(({ citation }, offset) => (
                    <span
                      key={citation.chunk_id}
                      className="rounded bg-brand-50 px-1 text-[0.625rem] font-semibold text-brand-700"
                    >
                      {startIndex + offset}
                    </span>
                  ))}
                </span>
                {count === 1 ? '1 source' : `${count} sources`}
                <ChevronDown
                  className={cn('h-3 w-3 transition-transform', open && 'rotate-180')}
                  aria-hidden="true"
                />
              </button>

              {open && (
                <ul id={panelId} className="mt-2 space-y-2">
                  {groups.map(({ citation, chunkIds }, offset) => (
                    <CitationCard
                      key={citation.chunk_id}
                      citation={citation}
                      index={startIndex + offset}
                      chunkCount={chunkIds.length}
                    />
                  ))}
                </ul>
              )}
            </>
          ) : (
            <p className="mt-1.5 text-xs italic text-ink-subtle">
              No source attached to this statement.
            </p>
          )}
        </div>
      </div>
    </li>
  )
}
