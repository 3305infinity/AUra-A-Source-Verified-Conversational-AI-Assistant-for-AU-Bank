/**
 * Wire types for `POST /api/v1/assistant/query`.
 *
 * Source of truth: `apps/api/app/schemas/assistant.py`, plus the enums in
 * `apps/api/app/services/assistant/{intent,state}.py` and
 * `calculators/fd.py`.
 *
 * ## Money is a string here, deliberately
 *
 * The backend types every monetary and rate field as `Decimal`, which Pydantic
 * serialises as a JSON **string** (`"10746.95"`). These stay `string` all the
 * way to the DOM. Parsing them into a JavaScript `number` would move exact
 * decimal arithmetic into binary floating point, and `0.1 + 0.2` problems in a
 * displayed instalment are not acceptable in a banking interface. The backend
 * has already rounded and formatted for presentation; the frontend's job is to
 * show that value unchanged.
 */
import type { AbstentionReason, Answer, EvidenceStrength, Language } from './types'

/** `Intent` — which workflow the deterministic router selected. */
export type Intent =
  | 'faq'
  | 'product_discovery'
  | 'product_comparison'
  | 'emi_calculation'
  | 'fd_calculation'
  | 'eligibility_documents'
  | 'official_link'
  | 'account_handoff'
  | 'out_of_scope'

/** `AssistantStatus` — how the workflow ended. */
export type AssistantStatus =
  | 'completed'
  | 'insufficient_evidence'
  /** A calculation is missing an input; the user must supply it. */
  | 'needs_input'
  /** Account-specific: route the user to an authenticated channel. */
  | 'handoff'
  | 'refused'
  | 'failed'

export type CompoundingFrequency =
  | 'simple'
  | 'annually'
  | 'half_yearly'
  | 'quarterly'
  | 'monthly'

/** `CalculationInputsRead`. Decimals arrive as strings. */
export interface CalculationInputs {
  principal: string | null
  annual_rate_percent: string | null
  tenure_months: number | null
  compounding: CompoundingFrequency | null
  /** Which fields were parsed out of the question rather than supplied. */
  inferred_fields: string[]
}

/** `CalculationInputsWrite` — what a client may send. */
export interface CalculationInputsWrite {
  principal?: string | null
  annual_rate_percent?: string | null
  tenure_months?: number | null
  compounding?: CompoundingFrequency | null
}

/** `EmiRead`. */
export interface EmiResult {
  principal: string
  annual_rate_percent: string
  tenure_months: number
  monthly_emi: string
  total_payment: string
  total_interest: string
}

/** `FdRead`. */
export interface FdResult {
  principal: string
  annual_rate_percent: string
  tenure_months: number
  compounding: CompoundingFrequency
  maturity_amount: string
  interest_earned: string
}

/**
 * `ComparisonCellRead`.
 *
 * A `null` value means the retrieved documents did not state this attribute
 * for this product. It is explicitly **not** zero, not "none", and not carried
 * over from the other product — the UI must render it as a stated absence.
 */
export interface ComparisonCell {
  product: string
  value: string | null
}

/** `ComparisonRowRead`. */
export interface ComparisonRow {
  attribute: string
  values: ComparisonCell[]
}

/** `AssistantQuery`. */
export interface AssistantQueryRequest {
  question: string
  language?: Language | null
  top_k?: number | null
  calculation?: CalculationInputsWrite | null
  include_assessment?: boolean
}

/** `AssistantResponse`. */
export interface AssistantResponse {
  question: string
  intent: Intent
  /** Names the routing rule that fired. Never quotes the question back. */
  route_reason: string
  status: AssistantStatus
  message: string
  /** Assumptions, caveats and limitations. Always present. */
  notes: string[]
  /** The grounded answer, when an evidence-backed workflow ran. */
  answer: Answer | null
  emi: EmiResult | null
  fd: FdResult | null
  calculation_inputs: CalculationInputs | null
  products: string[]
  comparison: ComparisonRow[]
  /** Only URLs read from a cited document's stored address. Never composed. */
  official_urls: string[]
  retrieval_assessment: {
    strength: EvidenceStrength
    should_abstain: boolean
    reason: AbstentionReason
    explanation: string
    result_count: number
    strong_count: number
    best_dense_score: number | null
    best_rrf_score: number | null
    citation_gaps: string[]
    thresholds_calibrated: boolean
  } | null
  /**
   * The question actually retrieved for, when a follow-up reference was
   * resolved from earlier turns. `null` means the question was taken exactly
   * as typed.
   *
   * Showing this is not optional polish. An answer about credit card fees in
   * reply to "what about its fees?" is only trustworthy if the reader can see
   * which product was understood — and correct it when the guess was wrong.
   */
  resolved_question: string | null
  /** Products carried in from earlier turns to fill the reference. */
  referents: string[]
  /**
   * A reference was detected but nothing in recent history resolved it. Lets
   * the UI explain an abstention as "I could not tell what 'it' meant" rather
   * than "the documents do not cover this", which would be false.
   */
  unresolved_reference: boolean
}
