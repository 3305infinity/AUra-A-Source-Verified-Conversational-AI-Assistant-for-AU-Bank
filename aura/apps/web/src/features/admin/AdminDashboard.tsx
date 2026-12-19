/**
 * The crawl control plane.
 *
 * Every figure on this page is read from the API at mount. There is no
 * hardcoded count, no placeholder total and no "approximately" — a dashboard
 * that shows plausible numbers when the pipeline is broken is worse than one
 * that shows nothing, because it is believed.
 *
 * Two distinctions the layout is built around, because collapsing either is
 * how a corpus gets reported as working when it is not:
 *
 * * **Discovered is not approved.** A URL in the inventory is a URL that
 *   exists. Only an approved source may be fetched.
 * * **Crawled is not indexed.** A page can be fetched and still fail to
 *   extract, and only an ACTIVE version is served to a user.
 */
import { useState } from 'react'

import { Section } from './Section'
import { StatTile } from './StatTile'
import { InventoryTable } from './InventoryTable'
import { RunHistory } from './RunHistory'
import { useAdminCorpus } from './useAdminCorpus'
import { AnswerAnalyticsPanel } from './AnswerAnalyticsPanel'
import { useAnswerAnalytics } from './useAnswerAnalytics'

function formatTimestamp(value: string | null): string {
  if (!value) return 'Never'
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return 'Unknown'
  return parsed.toLocaleString()
}

export function AdminDashboard() {
  const corpus = useAdminCorpus()
  const answers = useAnswerAnalytics()
  const [selected, setSelected] = useState<string[]>([])
  const { overview, overviewState, overviewError } = corpus

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6 p-4 sm:p-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Corpus, answers and feedback</h1>
          <p className="text-sm text-slate-600">
            Source discovery, crawl status and ingestion for the AU Bank knowledge base, and what
            happened to the answers built from it.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => {
              corpus.refreshAll()
              answers.reload()
            }}
            className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Reload figures
          </button>
          <button
            type="button"
            onClick={corpus.startFullRefresh}
            disabled={corpus.actionPending || overview?.running_refresh != null}
            className="rounded bg-brand-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {overview?.running_refresh ? 'Refresh running…' : 'Trigger full refresh'}
          </button>
          <button
            type="button"
            onClick={corpus.retryAllFailures}
            disabled={corpus.actionPending}
            className="rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Retry eligible failures
          </button>
        </div>
      </header>

      {corpus.actionNotice && (
        <div
          role="status"
          className="flex items-start justify-between gap-3 rounded border border-brand-200 bg-brand-50 px-3 py-2 text-sm text-brand-900"
        >
          <span>{corpus.actionNotice}</span>
          <button
            type="button"
            onClick={corpus.dismissNotice}
            className="shrink-0 font-medium underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {overviewState === 'loading' && (
        <p className="text-sm text-slate-600">Loading corpus figures…</p>
      )}
      {overviewState === 'error' && (
        <div role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
          <p className="font-medium">The corpus figures could not be loaded.</p>
          <p>{overviewError}</p>
          <button type="button" onClick={corpus.refreshAll} className="mt-1 font-medium underline">
            Try again
          </button>
        </div>
      )}

      {overview && (
        <>
          <Section
            title="Freshness"
            hint="A failed run never advances the last-successful time."
          >
            <dl className="grid gap-3 sm:grid-cols-3">
              <StatTile
                label="Last successful refresh"
                value={formatTimestamp(overview.last_successful_refresh_at)}
                wide
              />
              <StatTile
                label="Next scheduled refresh"
                value={
                  overview.next_scheduled_refresh_at
                    ? formatTimestamp(overview.next_scheduled_refresh_at)
                    : 'As soon as the scheduler runs'
                }
                wide
              />
              <StatTile
                label="Current status"
                value={
                  overview.running_refresh
                    ? `Running since ${formatTimestamp(overview.running_refresh.started_at)}`
                    : 'Idle'
                }
                wide
              />
            </dl>
            <p className="mt-2 text-xs text-slate-500">
              Refresh interval: every {overview.refresh_interval_hours} hours.
            </p>
          </Section>

          <Section
            title="Inventory"
            hint="Discovered is what exists. Relevant is what the rules want. Approved is what AUra is allowed to fetch."
          >
            <dl className="grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
              <StatTile label="URLs discovered" value={overview.discovered} />
              <StatTile label="Relevant" value={overview.relevant} />
              <StatTile label="Excluded" value={overview.excluded} />
              <StatTile label="Approved sources" value={overview.approved_sources} />
              <StatTile label="Awaiting approval" value={overview.awaiting_approval} />
            </dl>
          </Section>

          <Section
            title="Ingestion"
            hint="Crawled means fetched. Indexed means an active version retrieval will actually serve."
          >
            <dl className="grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
              <StatTile label="Successfully crawled" value={overview.crawled} />
              <StatTile label="Indexed documents" value={overview.indexed_documents} />
              <StatTile label="PDFs discovered" value={overview.pdfs_discovered} />
              <StatTile label="PDFs indexed" value={overview.pdfs_indexed} />
              <StatTile label="Failed URLs" value={overview.failed} tone={overview.failed > 0 ? 'warn' : 'plain'} />
            </dl>
            {overview.stale_sources > 0 && (
              <p className="mt-2 text-xs text-amber-700">
                {overview.stale_sources} approved source(s) have not been crawled successfully
                within the refresh interval.
              </p>
            )}
            {/* A bare failure count cannot be acted on. 403 means the site is
                refusing this crawler and retrying will not help; 404 means the
                sitemap lists pages that are gone. Different jobs. */}
            {/* `?? {}` because the admin decoders are deliberately shallow
                identity casts, so an API older than this field delivers
                `undefined` rather than failing at the boundary. A dashboard
                that white-screens is worse than one missing a panel. */}
            {Object.keys(overview.failure_breakdown ?? {}).length > 0 && (
              <div className="mt-2">
                <ul className="flex flex-wrap gap-2">
                  {Object.entries(overview.failure_breakdown ?? {}).map(([status, count]) => (
                    <li
                      key={status}
                      className="rounded bg-amber-50 px-2 py-1 text-xs text-amber-800"
                    >
                      <span className="font-medium">HTTP {status}</span>: {count}
                    </li>
                  ))}
                </ul>
                {(overview.failure_breakdown?.['403'] ?? 0) > 0 && (
                  <p className="mt-2 text-xs text-amber-700">
                    The site is refusing this crawler (HTTP 403). Retrying will not change
                    that — the crawler needs to be allowlisted by the site owner, or the
                    documents supplied directly through an approved import. Until then no
                    content from this source is indexed.
                  </p>
                )}
              </div>
            )}
          </Section>

          {Object.keys(overview.exclusion_breakdown).length > 0 && (
            <Section title="Why URLs were excluded" hint="Every exclusion carries a recorded reason.">
              <ul className="flex flex-wrap gap-2">
                {Object.entries(overview.exclusion_breakdown).map(([name, count]) => (
                  <li
                    key={name}
                    className="rounded bg-slate-100 px-2 py-1 text-xs text-slate-700"
                  >
                    <span className="font-medium">{name}</span>: {count}
                  </li>
                ))}
              </ul>
            </Section>
          )}
        </>
      )}

      <AnswerAnalyticsPanel
        analytics={answers.analytics}
        analyticsState={answers.analyticsState}
        analyticsError={answers.analyticsError}
        feedback={answers.feedback}
        feedbackState={answers.feedbackState}
        feedbackError={answers.feedbackError}
        windowDays={answers.windowDays}
      />

      <Section
        title="Recent crawl runs"
        hint="A run that did not finish is shown as interrupted, never as a success."
      >
        <RunHistory runs={corpus.runs} state={corpus.runsState} changes={corpus.changes} />
      </Section>

      <Section title="Source inventory">
        <InventoryTable
          corpus={corpus}
          selected={selected}
          onSelectionChange={setSelected}
          onRefreshSelected={() => {
            corpus.startSelectedRefresh(selected)
            setSelected([])
          }}
        />
      </Section>
    </div>
  )
}
