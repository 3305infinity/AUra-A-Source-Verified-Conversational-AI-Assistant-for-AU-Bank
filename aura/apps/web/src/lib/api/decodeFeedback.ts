/**
 * Decoders for the feedback endpoints.
 *
 * Same rule as every other decoder here: nothing is invented. A missing
 * required field throws, and the client turns that into a `malformed` error at
 * the boundary rather than letting `undefined` reach a component.
 *
 * `helpfulRate` is the field worth looking at twice. It is `number | null`,
 * and the null is load-bearing: an empty window has no rate, and rendering
 * that as 0% would tell an operator that every answer was unhelpful when in
 * fact nobody said anything at all.
 */
import type {
  Feedback,
  FeedbackAggregate,
  FeedbackRating,
  FeedbackReason,
  FeedbackReasonCounts,
} from './feedbackTypes'

type Obj = Record<string, unknown>

const RATINGS: readonly string[] = ['helpful', 'not_helpful']
const REASONS: readonly string[] = [
  'incorrect_answer',
  'missing_information',
  'irrelevant_result',
  'incorrect_citation',
  'wrong_language',
  'other',
]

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

function strOrNull(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function int(value: unknown, what: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(`${what}: expected a number`)
  }
  return value
}

function rate(value: unknown, what: string): number | null {
  if (value === null || value === undefined) return null
  return int(value, what)
}

function rating(value: unknown): FeedbackRating {
  const text = str(value, 'rating')
  if (!RATINGS.includes(text)) throw new Error(`rating: unknown value ${text}`)
  return text as FeedbackRating
}

function reason(value: unknown): FeedbackReason | null {
  if (value === null || value === undefined) return null
  const text = str(value, 'reason')
  if (!REASONS.includes(text)) throw new Error(`reason: unknown value ${text}`)
  return text as FeedbackReason
}

function stringsOrNull(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  return value.filter((item): item is string => typeof item === 'string')
}

export function decodeFeedback(body: unknown): Feedback {
  const root = asObject(body, 'feedback')
  return {
    id: str(root.id, 'feedback.id'),
    messageId: str(root.message_id, 'feedback.message_id'),
    conversationId: str(root.conversation_id, 'feedback.conversation_id'),
    rating: rating(root.rating),
    reason: reason(root.reason),
    comment: strOrNull(root.comment),
    answerStatus: strOrNull(root.answer_status),
    answerIntent: strOrNull(root.answer_intent),
    answerLanguage: strOrNull(root.answer_language),
    citedSourceVersionIds: stringsOrNull(root.cited_source_version_ids),
    withdrawnAt: strOrNull(root.withdrawn_at),
    createdAt: str(root.created_at, 'feedback.created_at'),
    updatedAt: str(root.updated_at, 'feedback.updated_at'),
  }
}

function decodeReasonCounts(value: unknown): FeedbackReasonCounts {
  const root = asObject(value, 'by_reason')
  const count = (key: string): number => int(root[key] ?? 0, `by_reason.${key}`)
  return {
    incorrect_answer: count('incorrect_answer'),
    missing_information: count('missing_information'),
    irrelevant_result: count('irrelevant_result'),
    incorrect_citation: count('incorrect_citation'),
    wrong_language: count('wrong_language'),
    other: count('other'),
  }
}

export function decodeFeedbackAggregate(body: unknown): FeedbackAggregate {
  const root = asObject(body, 'feedback summary')
  return {
    since: str(root.since, 'summary.since'),
    total: int(root.total, 'summary.total'),
    helpful: int(root.helpful, 'summary.helpful'),
    notHelpful: int(root.not_helpful, 'summary.not_helpful'),
    helpfulRate: rate(root.helpful_rate, 'summary.helpful_rate'),
    byReason: decodeReasonCounts(root.by_reason),
  }
}
