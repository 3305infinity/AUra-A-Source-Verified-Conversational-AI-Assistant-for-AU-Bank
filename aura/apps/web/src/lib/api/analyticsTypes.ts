/**
 * Aggregate metrics over answers AUra has actually produced.
 *
 * The recurring shape is **`null` rather than `0`** for "nothing to divide".
 * A panel reading "0% of claims cited" when no claim was made reports a
 * catastrophe that did not happen, and an operator who learns to ignore that
 * panel will ignore it on the day it is real.
 *
 * Metric definitions live in `services/analytics.py` and `docs/analytics.md`,
 * not here and not in a chart legend — a definition that lives only in a
 * legend gets reinterpreted by whoever reads it next.
 */

export interface LatencyRead {
  sampleSize: number
  /**
   * Whether the sample is large enough to quote. The percentiles are returned
   * either way: hiding them teaches an operator that the panel is broken,
   * while labelling them says exactly what is and is not known.
   */
  isMeaningful: boolean
  p50Ms: number | null
  p95Ms: number | null
  p99Ms: number | null
  maxMs: number | null
}

export interface UsageRead {
  available: boolean
  /** Specific to what actually ran, so an operator can tell "nothing calls a
   *  model" from "the thing that reports this was never invoked". */
  reason: string
  totalInputTokens: number | null
  totalOutputTokens: number | null
  estimatedCostUsd: number | null
}

export interface AnswerAnalytics {
  since: string
  /** Assistant turns in the window. The matching user turns are not counted. */
  totalQuestions: number
  byState: Record<string, number>
  byLanguage: Record<string, number>
  byIntent: Record<string, number>
  byProvider: Record<string, number>
  providerFailures: number
  /**
   * Answers that ended `insufficient_evidence`. Operationally a retrieval
   * failure; **not** a defect count. Abstaining is correct behaviour, and on
   * an empty corpus it is the only correct behaviour.
   */
  retrievalFailures: number
  claimsTotal: number
  claimsWithCitations: number
  /** `null` when no claims were produced in the window. */
  citationCoverage: number | null
  latency: LatencyRead
  tokens: UsageRead
}
