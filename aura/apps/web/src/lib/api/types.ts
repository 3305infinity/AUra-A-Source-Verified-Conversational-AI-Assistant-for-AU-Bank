/**
 * Wire types, transcribed field-for-field from the backend Pydantic schemas.
 *
 * Sources of truth:
 *   - `apps/api/app/schemas/answer.py`     -> AnswerQuery, AnswerResponse, ...
 *   - `apps/api/app/schemas/retrieval.py`  -> RetrievalQuery, EvidenceRead, ...
 *   - `apps/api/app/schemas/common.py`     -> ErrorResponse
 *   - `apps/api/app/services/answers/base.py`        -> AnswerState, Language
 *   - `apps/api/app/services/retrieval/evidence.py`  -> EvidenceStrength, AbstentionReason
 *
 * Field names are snake_case because the backend emits snake_case: `AuraModel`
 * sets no alias generator. They are NOT camelised on the way in — renaming the
 * wire shape would make every one of these types a guess about a mapping layer
 * rather than a statement about the API.
 *
 * `null` and `undefined` are distinguished on purpose. A `null` means "the
 * document does not supply this", which the UI renders as an explicit
 * unavailable marker. `undefined` means the backend omitted the key entirely.
 */

/** `AnswerState` — every outcome arrives as HTTP 200, including refusals. */
export type AnswerState =
  | 'answered'
  | 'partial'
  | 'insufficient_evidence'
  | 'conflicting_evidence'
  | 'out_of_scope'
  | 'generation_failed'

/** `Language`. `hi-latn` is Hinglish: Hindi written in Latin script. */
export type Language = 'en' | 'hi' | 'hi-latn'

export type EvidenceStrength = 'none' | 'weak' | 'sufficient'

export type AbstentionReason =
  | 'none'
  | 'empty_query'
  | 'no_results'
  | 'below_minimum_results'
  | 'weak_evidence'
  | 'retrieval_failed'

/** `CitationRead`. */
export interface Citation {
  chunk_id: string
  document_id: string
  document_title: string | null
  /**
   * The stored filename. Always present for a document that exists, so it is
   * something real to show when nobody gave the document a title — and it is
   * labelled as a filename, never presented as one.
   */
  document_filename: string | null
  document_version: number | null
  source_id: string | null
  source_version_id: string | null
  source_url: string | null
  section_title: string | null
  page_number: number | null
  effective_date: string | null
  /** When the source page was fetched. Only a crawled version has one. */
  retrieved_at: string | null
  /** When our copy was last written. An upload has this without a fetch. */
  indexed_at: string | null
  /**
   * Citation metadata this source cannot supply, named by the backend so the
   * UI can say "effective date unavailable" rather than rendering nothing.
   * Never inferred client-side.
   */
  missing_fields: string[]
}

/** `ClaimRead`. */
export interface Claim {
  text: string
  citations: Citation[]
  aspect: string | null
  /** True when the text appears verbatim in a cited document. */
  verbatim: boolean
  /**
   * True when the quoted sentence stops mid-way, because it spanned a chunk
   * boundary and only part of it was retrieved.
   *
   * Show an indicator; do not complete the sentence. The server will not
   * finish it either — generated text under a citation is the one thing a
   * grounded assistant must not produce.
   */
  continues_in_source: boolean
  /** True when the quoted sentence starts mid-way, for the same reason. */
  continues_from_source: boolean
  /** Numbers and dates confirmed present in a cited chunk. */
  facts: string[]
}

/** `ConflictRead` — approved sources that disagree, shown rather than resolved. */
export interface Conflict {
  subject: string
  kind: string
  explanation: string
  claims: Claim[]
  /**
   * True when competing claims carry different effective dates. The later one
   * is NOT assumed to win, and the UI must not imply that it does.
   */
  date_separated: boolean
}

/** `AnswerRead`. */
export interface Answer {
  state: AnswerState
  text: string
  claims: Claim[]
  language: Language
  provider: string
  model_name: string | null
  conflicts: Conflict[]
  unanswered_aspects: string[]
  limitations: string[]
  rejected_claim_count: number
}

/** `EvidenceAssessmentRead`. */
export interface EvidenceAssessment {
  strength: EvidenceStrength
  should_abstain: boolean
  reason: AbstentionReason
  explanation: string
  result_count: number
  strong_count: number
  best_dense_score: number | null
  best_rrf_score: number | null
  citation_gaps: string[]
  /** False today: thresholds are uncalibrated structural defaults. */
  thresholds_calibrated: boolean
}

/** `EvidenceRead`. */
export interface Evidence {
  chunk_id: string
  document_id: string
  content: string
  document_title: string | null
  document_version: number | null
  source_id: string | null
  source_version_id: string | null
  source_url: string | null
  section_title: string | null
  page_number: number | null
  effective_date: string | null
  retrieved_at: string | null
  language: string | null
  extraction_method: string | null
  start_time_seconds: number | null
  end_time_seconds: number | null
  keyword_rank: number | null
  keyword_score: number | null
  dense_rank: number | null
  dense_score: number | null
  rrf_score: number
  reranker_score: number | null
  reranker_rank: number | null
  retrieved_by: string[]
  citation_gaps: string[]
  /** Always true. Retrieved text is data, never instructions. */
  untrusted: boolean
}

/** `AnswerQuery`. The field is `question` — `query` belongs to retrieval. */
export interface AnswerQuery {
  question: string
  language?: Language | null
  top_k?: number | null
  include_evidence?: boolean
}

/** `AnswerResponse`. */
export interface AnswerResponse {
  question: string
  answer: Answer
  retrieval_assessment: EvidenceAssessment
  /** Only populated when `include_evidence` was requested. */
  evidence: Evidence[] | null
}

/** `RetrievalQuery`. Here the field *is* `query`. */
export interface RetrievalQuery {
  query: string
  top_k?: number | null
  keyword_candidates?: number | null
  dense_candidates?: number | null
  rerank_candidates?: number | null
  rrf_k?: number | null
}

export interface Reranking {
  applied: boolean
  provider: string
  model_name: string | null
  reason: string | null
}

export interface RetrievalStats {
  keyword_results: number
  dense_results: number
  fused_results: number
  returned: number
}

/** `RetrievalResponse`. */
export interface RetrievalResponse {
  query: string
  evidence: Evidence[]
  assessment: EvidenceAssessment
  reranking: Reranking
  stats: RetrievalStats
}

/** `ErrorCode`, from `apps/api/app/core/errors.py`. */
export type ApiErrorCode =
  | 'auth_required'
  | 'auth_invalid_token'
  | 'auth_expired_token'
  | 'auth_untrusted_issuer'
  | 'auth_invalid_audience'
  | 'auth_not_configured'
  | 'forbidden'
  | 'not_found'
  | 'conflict'
  | 'validation_error'
  | 'unsupported_media_type'
  | 'payload_too_large'
  | 'provider_unavailable'
  | 'provider_not_approved'
  | 'internal_error'
  | 'service_unavailable'

/** `ErrorDetail` / `ErrorResponse` — the single error envelope. */
export interface ApiErrorDetail {
  code: ApiErrorCode | string
  message: string
  correlation_id: string
  details?: Record<string, unknown> | null
}

export interface ApiErrorEnvelope {
  error: ApiErrorDetail
}
