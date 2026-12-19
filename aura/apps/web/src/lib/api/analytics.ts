/**
 * The analytics endpoints, with their decoder.
 *
 * Small enough to keep the decoder alongside the calls. The rule is the same
 * as everywhere else: nothing is invented. A missing required field throws and
 * becomes a `malformed` error at the boundary rather than an `undefined`
 * rendering as `NaN%` on a dashboard somebody is making decisions from.
 */
import { requestJson, type RequestOptions } from './client'
import type { AnswerAnalytics, LatencyRead, UsageRead } from './analyticsTypes'

type Obj = Record<string, unknown>

function asObject(value: unknown, what: string): Obj {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new Error(`${what}: expected an object`)
  }
  return value as Obj
}

function str(value: unknown, what: string): string {
  if (typeof value !== 'string') throw new Error(`${what}: expected a string`)
  return value
}

function int(value: unknown, what: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(`${what}: expected a number`)
  }
  return value
}

/** A number the server may legitimately have none of. Null is preserved. */
function nullableNumber(value: unknown, what: string): number | null {
  if (value === null || value === undefined) return null
  return int(value, what)
}

function counts(value: unknown, what: string): Record<string, number> {
  const root = asObject(value, what)
  const out: Record<string, number> = {}
  for (const [key, count] of Object.entries(root)) out[key] = int(count, `${what}.${key}`)
  return out
}

function decodeLatency(value: unknown): LatencyRead {
  const root = asObject(value, 'latency')
  return {
    sampleSize: int(root.sample_size, 'latency.sample_size'),
    isMeaningful: root.is_meaningful === true,
    p50Ms: nullableNumber(root.p50_ms, 'latency.p50_ms'),
    p95Ms: nullableNumber(root.p95_ms, 'latency.p95_ms'),
    p99Ms: nullableNumber(root.p99_ms, 'latency.p99_ms'),
    maxMs: nullableNumber(root.max_ms, 'latency.max_ms'),
  }
}

function decodeUsage(value: unknown): UsageRead {
  const root = asObject(value, 'tokens')
  return {
    available: root.available === true,
    reason: str(root.reason, 'tokens.reason'),
    totalInputTokens: nullableNumber(root.total_input_tokens, 'tokens.total_input_tokens'),
    totalOutputTokens: nullableNumber(root.total_output_tokens, 'tokens.total_output_tokens'),
    estimatedCostUsd: nullableNumber(root.estimated_cost_usd, 'tokens.estimated_cost_usd'),
  }
}

export function decodeAnswerAnalytics(body: unknown): AnswerAnalytics {
  const root = asObject(body, 'analytics')
  return {
    since: str(root.since, 'analytics.since'),
    totalQuestions: int(root.total_questions, 'analytics.total_questions'),
    byState: counts(root.by_state, 'analytics.by_state'),
    byLanguage: counts(root.by_language, 'analytics.by_language'),
    byIntent: counts(root.by_intent, 'analytics.by_intent'),
    byProvider: counts(root.by_provider, 'analytics.by_provider'),
    providerFailures: int(root.provider_failures, 'analytics.provider_failures'),
    retrievalFailures: int(root.retrieval_failures, 'analytics.retrieval_failures'),
    claimsTotal: int(root.claims_total, 'analytics.claims_total'),
    claimsWithCitations: int(root.claims_with_citations, 'analytics.claims_with_citations'),
    citationCoverage: nullableNumber(root.citation_coverage, 'analytics.citation_coverage'),
    latency: decodeLatency(root.latency),
    tokens: decodeUsage(root.tokens),
  }
}

function query(days?: number): string {
  return typeof days === 'number' ? `?days=${days}` : ''
}

/** This tenant's own answers. */
export function getAnswerAnalytics(
  days?: number,
  options?: RequestOptions,
): Promise<AnswerAnalytics> {
  return requestJson(
    `/v1/analytics/answers${query(days)}`,
    { method: 'GET' },
    decodeAnswerAnalytics,
    options,
  )
}

/**
 * Answers across every tenant. Admin only.
 *
 * Safe to compute across tenants because everything it returns is a count or
 * a percentile: no question text, no answer text, no conversation id and no
 * user identity appears in the response model.
 */
export function getAdminAnswerAnalytics(
  days?: number,
  options?: RequestOptions,
): Promise<AnswerAnalytics> {
  return requestJson(
    `/v1/admin/analytics/answers${query(days)}`,
    { method: 'GET' },
    decodeAnswerAnalytics,
    options,
  )
}
