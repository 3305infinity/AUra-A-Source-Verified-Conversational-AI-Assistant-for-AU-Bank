/**
 * The endpoints AUra exposes to a conversational client.
 *
 * Three are integrated: `POST /api/v1/assistant/query`,
 * `POST /api/v1/answers` and `POST /api/v1/retrieval/search`. The document,
 * source and admin routes are corpus-administration surfaces, not part of the
 * assistant, and are deliberately not wrapped here.
 *
 * `assistant/query` is the one the chat uses. It routes a question to a
 * workflow first — calculation, comparison, discovery, account handoff — and
 * returns the grounded `answer` for the evidence-backed ones, so it is a
 * superset of `/answers` rather than an alternative to it. `postAnswer` is
 * kept because it is the narrower contract: a caller that wants a grounded
 * answer and nothing else should not have to ignore eight null fields.
 */
import { requestJson, type RequestOptions } from './client'
import { decodeAnswerResponse, decodeRetrievalResponse } from './decode'
import { decodeAssistantResponse } from './decodeAssistant'
import type { AssistantQueryRequest, AssistantResponse } from './assistantTypes'
import type { AnswerQuery, AnswerResponse, RetrievalQuery, RetrievalResponse } from './types'

/**
 * Route a banking question through the workflow graph.
 *
 * Routing is deterministic and runs before retrieval, so an account-specific
 * question is handed off without any document being fetched to answer it.
 * Calculations are exact `Decimal` arithmetic performed server-side.
 *
 * Like `/answers`, every outcome is a 200: `status` carries what happened.
 * `needs_input` is the notable one — it means a calculation is missing an
 * input, and the caller should collect it and resend with `calculation`.
 */
export function postAssistantQuery(
  query: AssistantQueryRequest,
  options?: RequestOptions,
): Promise<AssistantResponse> {
  // `extra="forbid"` on the backend model turns an unknown key into a 422, and
  // an explicit `null` is not the same as an omitted field for the optional
  // calculation block — so only set what the caller actually provided.
  const body: Record<string, unknown> = { question: query.question }
  if (query.language) body.language = query.language
  if (typeof query.top_k === 'number') body.top_k = query.top_k
  if (typeof query.include_assessment === 'boolean') {
    body.include_assessment = query.include_assessment
  }

  if (query.calculation) {
    const calculation: Record<string, unknown> = {}
    const { principal, annual_rate_percent, tenure_months, compounding } = query.calculation
    if (principal != null && principal !== '') calculation.principal = principal
    if (annual_rate_percent != null && annual_rate_percent !== '') {
      calculation.annual_rate_percent = annual_rate_percent
    }
    if (typeof tenure_months === 'number') calculation.tenure_months = tenure_months
    if (compounding) calculation.compounding = compounding
    if (Object.keys(calculation).length > 0) body.calculation = calculation
  }

  return requestJson(
    '/v1/assistant/query',
    { method: 'POST', body: JSON.stringify(body) },
    decodeAssistantResponse,
    options,
  )
}

/**
 * Ask a question against the caller's corpus.
 *
 * Returns 200 for every outcome including refusals — `response.answer.state`
 * carries what actually happened. An abstention is not an error and must not
 * be rendered as one.
 */
export function postAnswer(
  query: AnswerQuery,
  options?: RequestOptions,
): Promise<AnswerResponse> {
  // `extra="forbid"` on the backend model turns an unknown key into a 422, so
  // only keys the caller actually set are sent.
  const body: Record<string, unknown> = { question: query.question }
  if (query.language) body.language = query.language
  if (typeof query.top_k === 'number') body.top_k = query.top_k
  if (typeof query.include_evidence === 'boolean') {
    body.include_evidence = query.include_evidence
  }

  return requestJson(
    '/v1/answers',
    { method: 'POST', body: JSON.stringify(body) },
    decodeAnswerResponse,
    options,
  )
}

/** Hybrid search. The request field here is `query`, not `question`. */
export function postRetrievalSearch(
  query: RetrievalQuery,
  options?: RequestOptions,
): Promise<RetrievalResponse> {
  const body: Record<string, unknown> = { query: query.query }
  if (typeof query.top_k === 'number') body.top_k = query.top_k

  return requestJson(
    '/v1/retrieval/search',
    { method: 'POST', body: JSON.stringify(body) },
    decodeRetrievalResponse,
    options,
  )
}
