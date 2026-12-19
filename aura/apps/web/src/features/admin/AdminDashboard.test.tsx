import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AdminDashboard } from './AdminDashboard'

/**
 * The dashboard's one job is to show what the API actually said.
 *
 * The failure this file guards against is a dashboard that looks healthy when
 * the pipeline is not — a hardcoded total, a placeholder "0" that is really
 * "unknown", a run badge that reads as success when the run never finished.
 * Each of those is worse than showing nothing, because it is believed.
 *
 * Deliberately *not* tested here: that every tile renders its label, or that
 * Tailwind classes are present. Those would inflate the count without
 * protecting anything.
 */

const OVERVIEW = {
  discovered: 3403,
  relevant: 829,
  excluded: 2574,
  pending: 0,
  approved_sources: 3,
  awaiting_approval: 826,
  crawled: 0,
  indexed_documents: 0,
  pdfs_discovered: 0,
  pdfs_indexed: 0,
  failed: 3,
  last_successful_refresh_at: null,
  next_scheduled_refresh_at: null,
  refresh_interval_hours: 24,
  running_refresh: null,
  exclusion_breakdown: { blog: 2063, marketing: 236 },
  category_breakdown: { 'interest-rates': 18 },
  // All three failures are the site refusing the crawler, which is the state
  // the live AU Bank source is actually in.
  failure_breakdown: { '403': 3 },
  stale_sources: 3,
}

const EMPTY_PAGE = { items: [], total: 0, limit: 25, offset: 0 }

/** An empty corpus that has nonetheless answered questions: every answer
 *  abstained, so there are no claims and therefore no citation coverage. */
const ANALYTICS = {
  since: '2026-11-18T00:00:00Z',
  total_questions: 7,
  by_state: { insufficient_evidence: 6, out_of_scope: 1 },
  by_language: { en: 7 },
  by_intent: { faq: 6, account_handoff: 1 },
  by_provider: { extractive: 7 },
  provider_failures: 0,
  retrieval_failures: 6,
  claims_total: 0,
  claims_with_citations: 0,
  citation_coverage: null,
  latency: {
    sample_size: 7,
    is_meaningful: false,
    p50_ms: 412,
    p95_ms: 980,
    p99_ms: 980,
    max_ms: 980,
  },
  tokens: {
    available: false,
    reason: "the configured answer provider 'extractive' calls no model",
    total_input_tokens: null,
    total_output_tokens: null,
    estimated_cost_usd: null,
  },
}

const FEEDBACK = {
  since: '2026-11-18T00:00:00Z',
  total: 4,
  helpful: 1,
  not_helpful: 3,
  helpful_rate: 0.25,
  by_reason: {
    incorrect_answer: 0,
    missing_information: 3,
    irrelevant_result: 0,
    incorrect_citation: 0,
    wrong_language: 0,
    other: 0,
  },
}

/** Routes the dashboard's calls; every response is what a test chose. */
function mockApi(
  overview: unknown = OVERVIEW,
  runs: unknown[] = [],
  analytics: unknown = ANALYTICS,
  feedback: unknown = FEEDBACK,
) {
  const calls: { url: string; method: string; body: unknown }[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    calls.push({
      url,
      method: init?.method ?? 'GET',
      body: init?.body ? JSON.parse(String(init.body)) : null,
    })

    const json = (value: unknown) =>
      new Response(JSON.stringify(value), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })

    if (url.includes('/analytics/answers')) return json(analytics)
    if (url.includes('/feedback/summary')) return json(feedback)
    if (url.includes('/overview')) return json(overview)
    if (url.includes('/runs')) return json({ ...EMPTY_PAGE, items: runs, total: runs.length })
    if (url.includes('/changes')) return json(EMPTY_PAGE)
    if (url.includes('/inventory')) return json(EMPTY_PAGE)
    if (url.includes('/refresh')) {
      return json({
        dispatched: true,
        already_running: false,
        running_run_id: null,
        detail: 'Refresh dispatched (manual_full).',
      })
    }
    if (url.includes('/retry')) return json({ reset: 3, detail: '3 URL(s) reset.' })
    throw new Error(`unexpected request: ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

beforeEach(() => {
  window.localStorage.clear()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('AdminDashboard', () => {
  it('shows the figures the API returned, not constants', async () => {
    mockApi()
    render(<AdminDashboard />)

    await waitFor(() => expect(screen.getByText('3403')).toBeInTheDocument())
    expect(screen.getByText('829')).toBeInTheDocument()
    expect(screen.getByText('2574')).toBeInTheDocument()
  })

  it('keeps discovered, approved, crawled and indexed as separate numbers', async () => {
    // The central honesty claim: 3,403 URLs exist, 3 are approved, none has
    // been fetched and none is indexed. A dashboard that let any of these
    // stand in for another would report an empty corpus as a working one.
    mockApi()
    render(<AdminDashboard />)

    await waitFor(() => expect(screen.getByText('3403')).toBeInTheDocument())
    expect(screen.getByText('Successfully crawled').closest('div')).toHaveTextContent('0')
    expect(screen.getByText('Indexed documents').closest('div')).toHaveTextContent('0')
    expect(screen.getByText('Approved sources').closest('div')).toHaveTextContent('3')
    expect(screen.getByText('Awaiting approval').closest('div')).toHaveTextContent('826')
  })

  it('says a corpus has never been refreshed rather than showing a date', async () => {
    mockApi()
    render(<AdminDashboard />)
    await waitFor(() => expect(screen.getByText('Never')).toBeInTheDocument())
  })

  it('does not invent a next-refresh time when nothing has succeeded', async () => {
    mockApi()
    render(<AdminDashboard />)
    await waitFor(() =>
      expect(screen.getByText('As soon as the scheduler runs')).toBeInTheDocument(),
    )
  })

  it('reports an unfinished run as interrupted, never as a success', async () => {
    mockApi(OVERVIEW, [
      {
        id: 'run-1',
        trigger: 'scheduled',
        status: 'interrupted',
        triggered_by: null,
        started_at: '2026-12-18T01:00:00Z',
        finished_at: '2026-12-18T02:00:00Z',
        heartbeat_at: '2026-12-18T01:05:00Z',
        urls_discovered: 3403,
        urls_eligible: 3,
        urls_crawled: 0,
        urls_changed: 0,
        urls_unchanged: 0,
        urls_failed: 3,
        documents_indexed: 0,
        pdfs_discovered: 0,
        pdfs_indexed: 0,
        failure_summary: 'HTTP 403 (3)',
      },
    ])
    render(<AdminDashboard />)

    await waitFor(() => expect(screen.getByText('interrupted')).toBeInTheDocument())
    expect(screen.queryByText('succeeded')).not.toBeInTheDocument()
    // The reason is shown, not hidden behind a generic failure message.
    expect(screen.getByText('HTTP 403 (3)')).toBeInTheDocument()
  })

  it('shows why URLs were excluded', async () => {
    mockApi()
    render(<AdminDashboard />)
    await waitFor(() => expect(screen.getByText(/blog/)).toBeInTheDocument())
    expect(screen.getByText(/2063/)).toBeInTheDocument()
  })

  it('says a 403 will not be fixed by retrying', async () => {
    // A bare "3 failed URLs" reads as something a retry might clear. When the
    // site is refusing the crawler outright, retrying is the wrong action and
    // the dashboard has to say so.
    mockApi()
    render(<AdminDashboard />)

    await waitFor(() => expect(screen.getAllByText(/HTTP 403/).length).toBeGreaterThan(0))
    expect(
      screen.getByText(/refusing this crawler .*Retrying will not change/s),
    ).toBeInTheDocument()
  })

  it('does not render a failure panel when nothing is failing', async () => {
    mockApi({ ...OVERVIEW, failed: 0, failure_breakdown: {} })
    render(<AdminDashboard />)

    await waitFor(() => expect(screen.getByText('3403')).toBeInTheDocument())
    expect(screen.queryByText(/HTTP 403/)).not.toBeInTheDocument()
  })

  it('triggers a full refresh without naming a tenant', async () => {
    const calls = mockApi()
    render(<AdminDashboard />)
    await waitFor(() => expect(screen.getByText('3403')).toBeInTheDocument())

    await userEvent.click(screen.getByRole('button', { name: 'Trigger full refresh' }))

    const refresh = await waitFor(() => {
      const found = calls.find((call) => call.url.includes('/refresh'))
      expect(found).toBeDefined()
      return found!
    })
    expect(refresh.method).toBe('POST')
    // Identity comes from the verified token. Nothing in the body may name a
    // tenant, or the browser would be a source of identity.
    expect(JSON.stringify(refresh.body)).not.toMatch(/owner|tenant|user_id/i)
  })

  it('tells the operator what the server said about the refresh', async () => {
    mockApi()
    render(<AdminDashboard />)
    await waitFor(() => expect(screen.getByText('3403')).toBeInTheDocument())

    await userEvent.click(screen.getByRole('button', { name: 'Trigger full refresh' }))
    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('Refresh dispatched'),
    )
  })

  it('will not start a second refresh while one is running', async () => {
    mockApi({ ...OVERVIEW, running_refresh: { ...OVERVIEW, id: 'r', status: 'running' } })
    render(<AdminDashboard />)

    await waitFor(() => expect(screen.getByText('3403')).toBeInTheDocument())
    expect(screen.getByRole('button', { name: /Refresh running/ })).toBeDisabled()
  })

  it('surfaces a failed load instead of rendering zeroes', async () => {
    // A failed request must not look like an empty corpus.
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('nope', { status: 500 })),
    )
    render(<AdminDashboard />)

    // Both the overview and the inventory fail, so there are two alerts; the
    // one that matters is the headline figures saying they are missing.
    await waitFor(() =>
      expect(screen.getByText('The corpus figures could not be loaded.')).toBeInTheDocument(),
    )
    expect(screen.queryByText('Successfully crawled')).not.toBeInTheDocument()
  })

  describe('answers and feedback', () => {
    it('reports no citation coverage rather than 0% when nothing was claimed', async () => {
      // Every answer abstained, so no claim was made. "0% cited" would read
      // as a catastrophe; "No data" is what actually happened.
      mockApi()
      render(<AdminDashboard />)

      await waitFor(() =>
        expect(screen.getByText('Citation coverage').closest('div')).toHaveTextContent('No data'),
      )
    })

    it('labels abstentions as a retrieval signal, not as wrong answers', async () => {
      mockApi()
      render(<AdminDashboard />)

      await waitFor(() =>
        expect(screen.getByText('Abstained (no evidence)').closest('div')).toHaveTextContent('6'),
      )
      expect(screen.getByText(/not.*a count of wrong answers/i)).toBeInTheDocument()
    })

    it('warns that a small latency sample is not a service level', async () => {
      mockApi()
      render(<AdminDashboard />)

      await waitFor(() => expect(screen.getByText('Latency (7 measured)')).toBeInTheDocument())
      expect(screen.getByText(/Too few measurements/)).toBeInTheDocument()
      // The figures are still shown. Hiding them teaches an operator that the
      // panel is broken.
      expect(screen.getByText('p50').closest('div')).toHaveTextContent('412 ms')
    })

    it('says why there is no token or cost figure instead of showing a zero', async () => {
      mockApi()
      render(<AdminDashboard />)

      await waitFor(() =>
        expect(screen.getByText(/calls no model/)).toBeInTheDocument(),
      )
      expect(screen.queryByText('Input tokens')).not.toBeInTheDocument()
      expect(screen.queryByText(/\$0\.0000/)).not.toBeInTheDocument()
    })

    it('shows the feedback totals the API returned', async () => {
      mockApi()
      render(<AdminDashboard />)

      await waitFor(() =>
        expect(screen.getByText('Not helpful').closest('div')).toHaveTextContent('3'),
      )
      expect(screen.getByText('Helpful rate').closest('div')).toHaveTextContent('25.0%')
      expect(screen.getByText('missing_information').closest('div')).toHaveTextContent('3')
    })

    it('keeps the corpus figures when only the answer aggregate fails', async () => {
      // The two halves load independently on purpose: an operator should
      // still see the one that worked rather than a blank page.
      const base = mockApi()
      const working = globalThis.fetch as unknown as (
        input: RequestInfo | URL,
        init?: RequestInit,
      ) => Promise<Response>
      vi.stubGlobal(
        'fetch',
        vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
          if (String(input).includes('/analytics/answers')) {
            return new Response('{}', { status: 500 })
          }
          return working(input, init)
        }),
      )
      expect(base).toBeDefined()

      render(<AdminDashboard />)

      await waitFor(() => expect(screen.getByText('3403')).toBeInTheDocument())
      // The feedback half of the same panel still rendered.
      await waitFor(() =>
        expect(screen.getByText('Not helpful').closest('div')).toHaveTextContent('3'),
      )
      expect(screen.queryByText('Questions answered')).not.toBeInTheDocument()
    })
  })
})
