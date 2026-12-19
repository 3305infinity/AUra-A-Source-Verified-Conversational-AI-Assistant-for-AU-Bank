/**
 * Answer quality and feedback, across tenants.
 *
 * Every figure here is read from the API at mount, over a bounded window.
 * There is no default, no placeholder and no cached total: before the first
 * response the panel says it is loading, because a zero is indistinguishable
 * from a real empty window and this dashboard exists to be believed.
 *
 * What the layout is built to keep apart
 * --------------------------------------
 * * **Abstentions are not defects.** `insufficient_evidence` is counted as a
 *   retrieval failure because operationally that is what it is — the corpus
 *   did not cover the question. It is not a count of wrong answers, and on
 *   AUra's current empty corpus it is the only correct outcome. The hint says
 *   so next to the number rather than in documentation nobody opens.
 * * **A percentile over four answers is not a service level.** The latencies
 *   are shown with their sample size and a warning when the sample is too
 *   small to quote, rather than hidden, which would teach an operator that
 *   the panel is broken.
 * * **Token usage and cost are not estimated.** Where the provider does not
 *   report them, the panel says why there is no number instead of showing a
 *   zero or a guess multiplied by a public price list.
 */
import { Section } from './Section'
import { StatTile } from './StatTile'
import type { AnswerAnalytics } from '@/lib/api/analyticsTypes'
import type { FeedbackAggregate } from '@/lib/api/feedbackTypes'
import type { LoadState } from './useAdminCorpus'

function percent(value: number | null): string {
  return value === null ? 'No data' : `${(value * 100).toFixed(1)}%`
}

function millis(value: number | null): string {
  return value === null ? 'No data' : `${value} ms`
}

function distribution(counts: Record<string, number>): { key: string; count: number }[] {
  return Object.entries(counts)
    .map(([key, count]) => ({ key, count }))
    .sort((left, right) => right.count - left.count)
}

/** A labelled count list. Deliberately not a chart: these are small integers
 *  over a handful of categories, and a bar chart of four numbers is harder to
 *  read than four numbers. */
function Distribution({
  title,
  counts,
  empty,
}: {
  title: string
  counts: Record<string, number>
  empty: string
}) {
  const rows = distribution(counts)
  return (
    <div className="rounded border border-slate-200 px-3 py-2">
      <p className="text-xs font-medium text-slate-600">{title}</p>
      {rows.length === 0 ? (
        <p className="mt-1 text-xs text-slate-500">{empty}</p>
      ) : (
        <dl className="mt-1 space-y-0.5">
          {rows.map((row) => (
            <div key={row.key} className="flex justify-between gap-3 text-sm">
              <dt className="truncate text-slate-700">{row.key}</dt>
              <dd className="font-semibold tabular-nums text-slate-900">{row.count}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  )
}

export function AnswerAnalyticsPanel({
  analytics,
  analyticsState,
  analyticsError,
  feedback,
  feedbackState,
  feedbackError,
  windowDays,
}: {
  analytics: AnswerAnalytics | null
  analyticsState: LoadState
  analyticsError: string | null
  feedback: FeedbackAggregate | null
  feedbackState: LoadState
  feedbackError: string | null
  windowDays: number
}) {
  return (
    <Section
      title="Answers and feedback"
      hint={`Aggregates over answers actually produced and stored, in the last ${windowDays} days. Counts and percentiles only — no question or answer text crosses a tenant boundary.`}
    >
      {analyticsState === 'loading' && <p className="text-sm text-slate-500">Loading figures…</p>}
      {analyticsState === 'error' && (
        <p className="text-sm text-red-700">{analyticsError ?? 'Figures could not be loaded.'}</p>
      )}

      {analytics && (
        <>
          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <StatTile label="Questions answered" value={analytics.totalQuestions} />
            <StatTile
              label="Abstained (no evidence)"
              value={analytics.retrievalFailures}
              tone={analytics.retrievalFailures > 0 ? 'warn' : 'plain'}
            />
            <StatTile
              label="Provider failures"
              value={analytics.providerFailures}
              tone={analytics.providerFailures > 0 ? 'warn' : 'plain'}
            />
            <StatTile
              label="Citation coverage"
              value={percent(analytics.citationCoverage)}
              wide
            />
          </dl>

          <p className="mt-2 text-xs text-slate-500">
            Abstentions are counted because the corpus did not cover the question. They are an
            operational signal, <strong>not</strong> a count of wrong answers — refusing to
            answer without evidence is the intended behaviour. Citation coverage reads
            &ldquo;No data&rdquo; rather than 0% when no claim was made.
          </p>

          <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            <Distribution
              title="Answer state"
              counts={analytics.byState}
              empty="No answers in this window."
            />
            <Distribution
              title="Workflow"
              counts={analytics.byIntent}
              empty="No answers in this window."
            />
            <Distribution
              title="Answer language"
              counts={analytics.byLanguage}
              empty="No answers in this window."
            />
            <Distribution
              title="Answer provider"
              counts={analytics.byProvider}
              empty="No answers in this window."
            />
          </div>

          <div className="mt-4">
            <p className="text-xs font-medium text-slate-600">
              Latency ({analytics.latency.sampleSize} measured)
            </p>
            {!analytics.latency.isMeaningful && (
              <p className="mt-0.5 text-xs text-amber-700">
                Too few measurements to read as a service level. The figures are shown so they
                are visible and labelled, not so they can be quoted.
              </p>
            )}
            <dl className="mt-1.5 grid grid-cols-2 gap-2 sm:grid-cols-4">
              <StatTile label="p50" value={millis(analytics.latency.p50Ms)} wide />
              <StatTile label="p95" value={millis(analytics.latency.p95Ms)} wide />
              <StatTile label="p99" value={millis(analytics.latency.p99Ms)} wide />
              <StatTile label="Slowest" value={millis(analytics.latency.maxMs)} wide />
            </dl>
            <p className="mt-1 text-xs text-slate-500">
              Measured around answer generation only, not the whole HTTP request, and reported as
              discrete percentiles — each figure is a duration some request actually had rather
              than an interpolation between two.
            </p>
          </div>

          <div className="mt-4">
            <p className="text-xs font-medium text-slate-600">Token usage and provider cost</p>
            {analytics.tokens.available ? (
              <dl className="mt-1.5 grid grid-cols-2 gap-2 sm:grid-cols-3">
                <StatTile label="Input tokens" value={analytics.tokens.totalInputTokens ?? 0} />
                <StatTile label="Output tokens" value={analytics.tokens.totalOutputTokens ?? 0} />
                <StatTile
                  label="Estimated cost"
                  value={
                    analytics.tokens.estimatedCostUsd === null
                      ? 'Not reported'
                      : `$${analytics.tokens.estimatedCostUsd.toFixed(4)}`
                  }
                  wide
                />
              </dl>
            ) : (
              <p className="mt-1 text-sm text-slate-700">
                Not measured. {analytics.tokens.reason}
              </p>
            )}
            <p className="mt-1 text-xs text-slate-500">
              Never estimated. A token guess multiplied by a public price list would look like a
              measurement and would not be one.
            </p>
          </div>
        </>
      )}

      <div className="mt-5 border-t border-slate-200 pt-4">
        <p className="text-xs font-medium text-slate-600">User feedback</p>
        {feedbackState === 'loading' && (
          <p className="mt-1 text-sm text-slate-500">Loading feedback…</p>
        )}
        {feedbackState === 'error' && (
          <p className="mt-1 text-sm text-red-700">
            {feedbackError ?? 'Feedback could not be loaded.'}
          </p>
        )}

        {feedback && (
          <>
            <dl className="mt-1.5 grid grid-cols-2 gap-2 sm:grid-cols-4">
              <StatTile label="Responses" value={feedback.total} />
              <StatTile label="Helpful" value={feedback.helpful} />
              <StatTile
                label="Not helpful"
                value={feedback.notHelpful}
                tone={feedback.notHelpful > 0 ? 'warn' : 'plain'}
              />
              <StatTile label="Helpful rate" value={percent(feedback.helpfulRate)} wide />
            </dl>

            <Distribution
              title="Reported problems"
              counts={Object.fromEntries(
                Object.entries(feedback.byReason).filter(([, count]) => count > 0),
              )}
              empty="No reasons were given."
            />

            <p className="mt-2 text-xs text-slate-500">
              Withdrawn feedback stops counting here. Feedback is a signal from readers, not an
              authority on what a banking document says: it is never treated as banking content
              and never becomes training data on its own.
            </p>
          </>
        )}
      </div>
    </Section>
  )
}
