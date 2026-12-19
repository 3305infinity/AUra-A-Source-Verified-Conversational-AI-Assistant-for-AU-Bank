/**
 * Response decoders.
 *
 * These are structural checks, not a validation library. The rule they follow
 * matters more than their thoroughness: **a missing field is never invented.**
 * Optional provenance (`source_url`, `effective_date`, ...) decodes to `null`,
 * which the UI renders as an explicit "unavailable" marker. Required fields
 * that are absent throw, and the client turns that into a `malformed` error at
 * the boundary rather than letting `undefined` reach a citation component and
 * render as an empty, authoritative-looking line.
 */
import type {
  Answer,
  AnswerResponse,
  AnswerState,
  Citation,
  Claim,
  Conflict,
  Evidence,
  EvidenceAssessment,
  Language,
  RetrievalResponse,
} from './types'

type Obj = Record<string, unknown>

function asObject(value: unknown, what: string): Obj {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new Error(`${what}: expected an object`)
  }
  return value as Obj
}

function asArray(value: unknown, what: string): unknown[] {
  if (!Array.isArray(value)) throw new Error(`${what}: expected an array`)
  return value
}

function str(value: unknown, what: string): string {
  if (typeof value !== 'string') throw new Error(`${what}: expected a string`)
  return value
}

/** Optional string: `null` and `undefined` both mean "not supplied". */
function strOrNull(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function numOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function num(value: unknown, what: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(`${what}: expected a number`)
  }
  return value
}

function bool(value: unknown, fallback = false): boolean {
  return typeof value === 'boolean' ? value : fallback
}

/** Array of strings, dropping anything that is not one. */
function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value.filter((item): item is string => typeof item === 'string')
}

const ANSWER_STATES: readonly AnswerState[] = [
  'answered',
  'partial',
  'insufficient_evidence',
  'conflicting_evidence',
  'out_of_scope',
  'generation_failed',
]

/**
 * An unrecognised state degrades to `generation_failed` rather than throwing.
 * If the backend adds a state this build has never heard of, showing the
 * cautious "could not complete" treatment is safer than discarding a response
 * the user is waiting on — and far safer than treating it as `answered`.
 */
function answerState(value: unknown): AnswerState {
  const candidate = typeof value === 'string' ? value : ''
  return (ANSWER_STATES as readonly string[]).includes(candidate)
    ? (candidate as AnswerState)
    : 'generation_failed'
}

const LANGUAGES: readonly Language[] = ['en', 'hi', 'hi-latn']

function language(value: unknown): Language {
  const candidate = typeof value === 'string' ? value : ''
  return (LANGUAGES as readonly string[]).includes(candidate) ? (candidate as Language) : 'en'
}

export function decodeCitation(raw: unknown): Citation {
  const o = asObject(raw, 'citation')
  return {
    chunk_id: str(o.chunk_id, 'citation.chunk_id'),
    document_id: str(o.document_id, 'citation.document_id'),
    document_title: strOrNull(o.document_title),
    document_filename: strOrNull(o.document_filename),
    document_version: numOrNull(o.document_version),
    source_id: strOrNull(o.source_id),
    source_version_id: strOrNull(o.source_version_id),
    source_url: strOrNull(o.source_url),
    section_title: strOrNull(o.section_title),
    page_number: numOrNull(o.page_number),
    effective_date: strOrNull(o.effective_date),
    retrieved_at: strOrNull(o.retrieved_at),
    indexed_at: strOrNull(o.indexed_at),
    missing_fields: stringList(o.missing_fields),
  }
}

export function decodeClaim(raw: unknown): Claim {
  const o = asObject(raw, 'claim')
  return {
    text: str(o.text, 'claim.text'),
    citations: asArray(o.citations ?? [], 'claim.citations').map(decodeCitation),
    aspect: strOrNull(o.aspect),
    verbatim: bool(o.verbatim),
    // Absent on a turn stored before the field existed. `false` is the safe
    // default: it shows no indicator, which is what an older turn's text
    // already looked like, rather than marking every historical claim as cut
    // off.
    continues_in_source: o.continues_in_source === true,
    continues_from_source: o.continues_from_source === true,
    facts: stringList(o.facts),
  }
}

export function decodeConflict(raw: unknown): Conflict {
  const o = asObject(raw, 'conflict')
  return {
    subject: str(o.subject, 'conflict.subject'),
    kind: str(o.kind, 'conflict.kind'),
    explanation: str(o.explanation, 'conflict.explanation'),
    claims: asArray(o.claims ?? [], 'conflict.claims').map(decodeClaim),
    date_separated: bool(o.date_separated),
  }
}

export function decodeAnswer(raw: unknown): Answer {
  const o = asObject(raw, 'answer')
  return {
    state: answerState(o.state),
    text: typeof o.text === 'string' ? o.text : '',
    claims: asArray(o.claims ?? [], 'answer.claims').map(decodeClaim),
    language: language(o.language),
    provider: typeof o.provider === 'string' ? o.provider : 'unknown',
    model_name: strOrNull(o.model_name),
    conflicts: asArray(o.conflicts ?? [], 'answer.conflicts').map(decodeConflict),
    unanswered_aspects: stringList(o.unanswered_aspects),
    limitations: stringList(o.limitations),
    rejected_claim_count:
      typeof o.rejected_claim_count === 'number' ? o.rejected_claim_count : 0,
  }
}

export function decodeAssessment(raw: unknown): EvidenceAssessment {
  const o = asObject(raw, 'retrieval_assessment')
  const strength = o.strength
  const reason = o.reason
  return {
    strength:
      strength === 'none' || strength === 'weak' || strength === 'sufficient'
        ? strength
        : 'none',
    should_abstain: bool(o.should_abstain, true),
    reason: typeof reason === 'string' ? (reason as EvidenceAssessment['reason']) : 'none',
    explanation: typeof o.explanation === 'string' ? o.explanation : '',
    result_count: typeof o.result_count === 'number' ? o.result_count : 0,
    strong_count: typeof o.strong_count === 'number' ? o.strong_count : 0,
    best_dense_score: numOrNull(o.best_dense_score),
    best_rrf_score: numOrNull(o.best_rrf_score),
    citation_gaps: stringList(o.citation_gaps),
    thresholds_calibrated: bool(o.thresholds_calibrated),
  }
}

export function decodeEvidence(raw: unknown): Evidence {
  const o = asObject(raw, 'evidence')
  return {
    chunk_id: str(o.chunk_id, 'evidence.chunk_id'),
    document_id: str(o.document_id, 'evidence.document_id'),
    content: str(o.content, 'evidence.content'),
    document_title: strOrNull(o.document_title),
    document_version: numOrNull(o.document_version),
    source_id: strOrNull(o.source_id),
    source_version_id: strOrNull(o.source_version_id),
    source_url: strOrNull(o.source_url),
    section_title: strOrNull(o.section_title),
    page_number: numOrNull(o.page_number),
    effective_date: strOrNull(o.effective_date),
    retrieved_at: strOrNull(o.retrieved_at),
    language: strOrNull(o.language),
    extraction_method: strOrNull(o.extraction_method),
    start_time_seconds: numOrNull(o.start_time_seconds),
    end_time_seconds: numOrNull(o.end_time_seconds),
    keyword_rank: numOrNull(o.keyword_rank),
    keyword_score: numOrNull(o.keyword_score),
    dense_rank: numOrNull(o.dense_rank),
    dense_score: numOrNull(o.dense_score),
    rrf_score: typeof o.rrf_score === 'number' ? o.rrf_score : 0,
    reranker_score: numOrNull(o.reranker_score),
    reranker_rank: numOrNull(o.reranker_rank),
    retrieved_by: stringList(o.retrieved_by),
    citation_gaps: stringList(o.citation_gaps),
    untrusted: bool(o.untrusted, true),
  }
}

export function decodeAnswerResponse(raw: unknown): AnswerResponse {
  const o = asObject(raw, 'response')
  return {
    question: str(o.question, 'response.question'),
    answer: decodeAnswer(o.answer),
    retrieval_assessment: decodeAssessment(o.retrieval_assessment),
    evidence: Array.isArray(o.evidence) ? o.evidence.map(decodeEvidence) : null,
  }
}

export function decodeRetrievalResponse(raw: unknown): RetrievalResponse {
  const o = asObject(raw, 'response')
  const reranking = asObject(o.reranking ?? {}, 'response.reranking')
  const stats = asObject(o.stats ?? {}, 'response.stats')
  return {
    query: str(o.query, 'response.query'),
    evidence: asArray(o.evidence ?? [], 'response.evidence').map(decodeEvidence),
    assessment: decodeAssessment(o.assessment),
    reranking: {
      applied: bool(reranking.applied),
      provider: typeof reranking.provider === 'string' ? reranking.provider : 'unknown',
      model_name: strOrNull(reranking.model_name),
      reason: strOrNull(reranking.reason),
    },
    stats: {
      keyword_results: typeof stats.keyword_results === 'number' ? stats.keyword_results : 0,
      dense_results: typeof stats.dense_results === 'number' ? stats.dense_results : 0,
      fused_results: typeof stats.fused_results === 'number' ? stats.fused_results : 0,
      returned: typeof stats.returned === 'number' ? stats.returned : 0,
    },
  }
}

export { num }
