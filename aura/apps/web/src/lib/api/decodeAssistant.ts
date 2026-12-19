/**
 * Decoder for `POST /api/v1/assistant/query`.
 *
 * Same rule as the answer decoder: nothing is invented. In particular a
 * comparison cell whose `value` is `null` decodes to `null` and stays that
 * way — the backend comment is explicit that this means "the documents did not
 * state this attribute for this product", not zero and not inherited from the
 * neighbouring product.
 *
 * Decimal strings are passed through untouched. See `assistantTypes.ts`.
 */
import { decodeAnswer, decodeAssessment } from './decode'
import type {
  AssistantResponse,
  AssistantStatus,
  CalculationInputs,
  ComparisonRow,
  CompoundingFrequency,
  EmiResult,
  FdResult,
  Intent,
} from './assistantTypes'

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

/** Decimals arrive as strings; a number is accepted and stringified rather than dropped. */
function decimalString(value: unknown, what: string): string {
  if (typeof value === 'string') return value
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  throw new Error(`${what}: expected a decimal string`)
}

function decimalOrNull(value: unknown): string | null {
  if (typeof value === 'string') return value
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return null
}

function intOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value.filter((item): item is string => typeof item === 'string')
}

const INTENTS: readonly Intent[] = [
  'faq',
  'product_discovery',
  'product_comparison',
  'emi_calculation',
  'fd_calculation',
  'eligibility_documents',
  'official_link',
  'account_handoff',
  'out_of_scope',
]

const STATUSES: readonly AssistantStatus[] = [
  'completed',
  'insufficient_evidence',
  'needs_input',
  'handoff',
  'refused',
  'failed',
]

const COMPOUNDING: readonly CompoundingFrequency[] = [
  'simple',
  'annually',
  'half_yearly',
  'quarterly',
  'monthly',
]

/** An unknown intent degrades to `faq`, which renders as a plain answer. */
function intent(value: unknown): Intent {
  const candidate = typeof value === 'string' ? value : ''
  return (INTENTS as readonly string[]).includes(candidate) ? (candidate as Intent) : 'faq'
}

/**
 * An unknown status degrades to `failed`, not `completed`. A state this build
 * does not recognise must never be presented as a successful result.
 */
function status(value: unknown): AssistantStatus {
  const candidate = typeof value === 'string' ? value : ''
  return (STATUSES as readonly string[]).includes(candidate)
    ? (candidate as AssistantStatus)
    : 'failed'
}

function compounding(value: unknown): CompoundingFrequency | null {
  const candidate = typeof value === 'string' ? value : ''
  return (COMPOUNDING as readonly string[]).includes(candidate)
    ? (candidate as CompoundingFrequency)
    : null
}

function decodeEmi(raw: unknown): EmiResult {
  const o = asObject(raw, 'emi')
  return {
    principal: decimalString(o.principal, 'emi.principal'),
    annual_rate_percent: decimalString(o.annual_rate_percent, 'emi.annual_rate_percent'),
    tenure_months: intOrNull(o.tenure_months) ?? 0,
    monthly_emi: decimalString(o.monthly_emi, 'emi.monthly_emi'),
    total_payment: decimalString(o.total_payment, 'emi.total_payment'),
    total_interest: decimalString(o.total_interest, 'emi.total_interest'),
  }
}

function decodeFd(raw: unknown): FdResult {
  const o = asObject(raw, 'fd')
  return {
    principal: decimalString(o.principal, 'fd.principal'),
    annual_rate_percent: decimalString(o.annual_rate_percent, 'fd.annual_rate_percent'),
    tenure_months: intOrNull(o.tenure_months) ?? 0,
    compounding: compounding(o.compounding) ?? 'annually',
    maturity_amount: decimalString(o.maturity_amount, 'fd.maturity_amount'),
    interest_earned: decimalString(o.interest_earned, 'fd.interest_earned'),
  }
}

function decodeInputs(raw: unknown): CalculationInputs {
  const o = asObject(raw, 'calculation_inputs')
  return {
    principal: decimalOrNull(o.principal),
    annual_rate_percent: decimalOrNull(o.annual_rate_percent),
    tenure_months: intOrNull(o.tenure_months),
    compounding: compounding(o.compounding),
    inferred_fields: stringList(o.inferred_fields),
  }
}

function decodeComparison(raw: unknown): ComparisonRow[] {
  if (!Array.isArray(raw)) return []
  return raw.map((entry) => {
    const row = asObject(entry, 'comparison row')
    const values = Array.isArray(row.values) ? row.values : []
    return {
      attribute: str(row.attribute, 'comparison.attribute'),
      values: values.map((cell) => {
        const c = asObject(cell, 'comparison cell')
        return {
          product: str(c.product, 'comparison.product'),
          // `null` survives as `null`. Never coerced to '' or '—' here; the
          // component decides how to show a stated absence.
          value: typeof c.value === 'string' ? c.value : null,
        }
      }),
    }
  })
}

export function decodeAssistantResponse(raw: unknown): AssistantResponse {
  const o = asObject(raw, 'response')
  return {
    question: str(o.question, 'response.question'),
    intent: intent(o.intent),
    route_reason: typeof o.route_reason === 'string' ? o.route_reason : '',
    status: status(o.status),
    message: typeof o.message === 'string' ? o.message : '',
    notes: stringList(o.notes),
    answer: o.answer === null || o.answer === undefined ? null : decodeAnswer(o.answer),
    emi: o.emi === null || o.emi === undefined ? null : decodeEmi(o.emi),
    fd: o.fd === null || o.fd === undefined ? null : decodeFd(o.fd),
    calculation_inputs:
      o.calculation_inputs === null || o.calculation_inputs === undefined
        ? null
        : decodeInputs(o.calculation_inputs),
    products: stringList(o.products),
    comparison: decodeComparison(o.comparison),
    official_urls: stringList(o.official_urls),
    retrieval_assessment:
      o.retrieval_assessment === null || o.retrieval_assessment === undefined
        ? null
        : decodeAssessment(o.retrieval_assessment),
    // Defaulted rather than required: a conversation stored before Request T
    // has a payload without these keys, and an old turn must still render.
    resolved_question:
      typeof o.resolved_question === 'string' && o.resolved_question.length > 0
        ? o.resolved_question
        : null,
    referents: stringList(o.referents),
    unresolved_reference: o.unresolved_reference === true,
  }
}
