/**
 * Response builders for tests.
 *
 * These mirror real backend payloads — the defaults were taken from actual
 * `POST /api/v1/answers` responses against the local corpus, including the
 * awkward parts: null `document_title`, null `source_url`, and the
 * `missing_fields` list that comes with them. Tests built on tidy fixtures
 * would pass while the UI silently rendered blanks for the real thing.
 */
import type { AssistantResponse } from '@/lib/api/assistantTypes'
import type {
  Answer,
  AnswerResponse,
  Citation,
  Claim,
  Conflict,
  EvidenceAssessment,
} from '@/lib/api/types'

export function makeCitation(overrides: Partial<Citation> = {}): Citation {
  return {
    chunk_id: '442bd46f-897e-4ec5-a6c5-95c6dac9df12',
    document_id: '28d07dd3-3f81-4603-a316-c4e25b12fb6b',
    document_title: null,
    document_filename: null,
    document_version: 1,
    source_id: null,
    source_version_id: null,
    source_url: null,
    section_title: null,
    page_number: null,
    effective_date: null,
    retrieved_at: null,
    indexed_at: null,
    missing_fields: ['source_url', 'document_title', 'effective_date', 'location'],
    ...overrides,
  }
}

export function makeClaim(overrides: Partial<Claim> = {}): Claim {
  return {
    text: 'The annual debit card fee is $199.',
    citations: [makeCitation()],
    aspect: null,
    verbatim: true,
    continues_in_source: false,
    continues_from_source: false,
    facts: [],
    ...overrides,
  }
}

export function makeConflict(overrides: Partial<Conflict> = {}): Conflict {
  return {
    subject: 'Annual debit card fee',
    kind: 'amount',
    explanation: 'Two approved sources state different amounts.',
    claims: [
      makeClaim({ text: 'The annual debit card fee is Rs. 199.' }),
      makeClaim({
        text: 'The annual debit card fee is Rs. 250.',
        citations: [makeCitation({ chunk_id: 'other-chunk' })],
      }),
    ],
    date_separated: false,
    ...overrides,
  }
}

export function makeAssessment(
  overrides: Partial<EvidenceAssessment> = {},
): EvidenceAssessment {
  return {
    strength: 'sufficient',
    should_abstain: false,
    reason: 'none',
    explanation: '3 of 4 passage(s) scored above the strong-evidence threshold.',
    result_count: 4,
    strong_count: 3,
    best_dense_score: 0.876,
    best_rrf_score: 0.0328,
    citation_gaps: ['source_url', 'document_title', 'effective_date'],
    thresholds_calibrated: false,
    ...overrides,
  }
}

export function makeAnswer(overrides: Partial<Answer> = {}): Answer {
  return {
    state: 'answered',
    text: 'The annual debit card fee is $199.',
    claims: [makeClaim()],
    language: 'en',
    provider: 'extractive',
    model_name: null,
    conflicts: [],
    unanswered_aspects: [],
    // A caveat written for the reader. The uncalibrated-thresholds sentence
    // that used to be here is classified as an internal note and is no longer
    // displayed, so as a default fixture it tested a hidden element.
    // `diagnostics.test.ts` covers that sentence directly.
    limitations: ['The cited documents attach conditions to this figure that the wording above does not state.'],
    rejected_claim_count: 0,
    ...overrides,
  }
}

export function makeAnswerResponse(
  overrides: Partial<AnswerResponse> = {},
): AnswerResponse {
  return {
    question: 'What is the annual debit card fee?',
    answer: makeAnswer(),
    retrieval_assessment: makeAssessment(),
    evidence: null,
    ...overrides,
  }
}

// --- assistant workflow responses -------------------------------------------

/**
 * Builders for `POST /api/v1/assistant/query`.
 *
 * Defaults were taken from real responses against the local backend, decimals
 * included — they arrive as JSON strings and stay strings all the way to the
 * DOM, so the fixtures use strings too. A fixture using numbers here would let
 * a float-formatting regression pass.
 */
export function makeAssistantResponse(
  overrides: Partial<AssistantResponse> = {},
): AssistantResponse {
  return {
    question: 'What is the annual debit card fee?',
    intent: 'faq',
    route_reason: 'published product information',
    status: 'completed',
    message: 'The annual debit card fee is $199.',
    notes: [],
    answer: makeAnswer(),
    emi: null,
    fd: null,
    calculation_inputs: null,
    products: [],
    comparison: [],
    official_urls: [],
    retrieval_assessment: makeAssessment(),
    // Defaults describe a first-turn question that referred to nothing, which
    // is what most fixtures mean. A follow-up test overrides them explicitly.
    resolved_question: null,
    referents: [],
    unresolved_reference: false,
    ...overrides,
  }
}

export function makeEmiResponse(
  overrides: Partial<AssistantResponse> = {},
): AssistantResponse {
  return makeAssistantResponse({
    question: 'EMI for 500000 at 10.5% for 60 months',
    intent: 'emi_calculation',
    route_reason: 'loan repayment calculation',
    status: 'completed',
    message:
      'On a principal of 500,000.00 at 10.5% a year over 60 months, the equated monthly instalment is 10,746.95.',
    answer: null,
    emi: {
      principal: '500000.00',
      annual_rate_percent: '10.5',
      tenure_months: 60,
      monthly_emi: '10746.95',
      total_payment: '644817.00',
      total_interest: '144817.00',
    },
    calculation_inputs: {
      principal: '500000',
      annual_rate_percent: '10.5',
      tenure_months: 60,
      compounding: null,
      inferred_fields: ['principal', 'annual_rate_percent', 'tenure_months'],
    },
    notes: [
      'The interest rate used is the one supplied in the request. It is NOT an AU Bank rate and was not read from any AU Bank document.',
    ],
    retrieval_assessment: null,
    ...overrides,
  })
}

export function makeNeedsInputResponse(
  overrides: Partial<AssistantResponse> = {},
): AssistantResponse {
  return makeAssistantResponse({
    question: 'Calculate EMI for a loan.',
    intent: 'emi_calculation',
    route_reason: 'loan repayment calculation',
    status: 'needs_input',
    message:
      'To calculate this, the following is still needed: principal amount, annual interest rate, tenure.',
    answer: null,
    calculation_inputs: {
      principal: null,
      annual_rate_percent: null,
      tenure_months: null,
      compounding: null,
      inferred_fields: [],
    },
    retrieval_assessment: null,
    ...overrides,
  })
}

export function makeHandoffResponse(
  overrides: Partial<AssistantResponse> = {},
): AssistantResponse {
  return makeAssistantResponse({
    question: 'Why was my card declined?',
    intent: 'account_handoff',
    route_reason: 'account-specific request',
    status: 'handoff',
    message:
      'This assistant provides general banking information from published documents and has no access to individual account details.',
    answer: null,
    retrieval_assessment: null,
    ...overrides,
  })
}

export function makeComparisonResponse(
  overrides: Partial<AssistantResponse> = {},
): AssistantResponse {
  return makeAssistantResponse({
    question: 'Compare savings account options.',
    intent: 'product_comparison',
    route_reason: 'comparison between products',
    status: 'completed',
    message: 'Two savings accounts appear in the retrieved documents.',
    answer: null,
    products: ['Regular Savings', 'Senior Savings'],
    comparison: [
      {
        attribute: 'Minimum balance',
        values: [
          { product: 'Regular Savings', value: 'Rs. 5,000 per quarter' },
          { product: 'Senior Savings', value: null },
        ],
      },
      {
        attribute: 'Annual debit card fee',
        values: [
          { product: 'Regular Savings', value: 'Rs. 199' },
          { product: 'Senior Savings', value: 'Exempt' },
        ],
      },
    ],
    retrieval_assessment: null,
    ...overrides,
  })
}
