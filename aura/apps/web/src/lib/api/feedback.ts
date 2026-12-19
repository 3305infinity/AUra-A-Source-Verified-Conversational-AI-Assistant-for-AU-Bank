/**
 * The answer-feedback endpoints.
 *
 * `PUT` rather than `POST` because feedback on one answer is one record. A
 * user who changes their mind updates it; they do not accumulate opinions.
 * The server enforces that with a unique constraint, so a double-click cannot
 * create two rows however the client behaves.
 *
 * None of these takes an owner or a user id. Tenancy comes from the verified
 * token, and a message id belonging to someone else is a 404 — not a 403,
 * which would confirm the message exists.
 */
import { requestJson, type RequestOptions } from './client'
import { decodeFeedback, decodeFeedbackAggregate } from './decodeFeedback'
import type { Feedback, FeedbackAggregate, FeedbackWrite } from './feedbackTypes'

function feedbackUrl(messageId: string): string {
  return `/v1/messages/${encodeURIComponent(messageId)}/feedback`
}

/**
 * Submit or update feedback on one answer.
 *
 * A comment carrying something credential-shaped is refused by the server
 * **before** the row is written, as a 422. That refusal is the feature: the
 * alternative is storing an OTP in a feedback table and redacting it later,
 * by which point it has been written to disk and replicated. The client shows
 * the message and keeps what the user typed so they can edit it.
 */
export function submitFeedback(
  messageId: string,
  feedback: FeedbackWrite,
  options?: RequestOptions,
): Promise<Feedback> {
  const body: Record<string, unknown> = { rating: feedback.rating }
  // `extra="forbid"` on the backend model turns an unknown key into a 422, and
  // an explicit null is not the same as an omitted optional field.
  if (feedback.reason) body.reason = feedback.reason
  if (feedback.comment) body.comment = feedback.comment

  return requestJson(
    feedbackUrl(messageId),
    { method: 'PUT', body: JSON.stringify(body) },
    decodeFeedback,
    options,
  )
}

/** Feedback already submitted on an answer, or a 404 if there is none. */
export function getFeedback(messageId: string, options?: RequestOptions): Promise<Feedback> {
  return requestJson(feedbackUrl(messageId), { method: 'GET' }, decodeFeedback, options)
}

/**
 * Withdraw feedback.
 *
 * Withdrawal, not deletion: the row is marked and stops counting. Request W
 * requires feedback to be correctable or withdrawable, and a user who decides
 * their complaint was mistaken should not be stuck with it in an aggregate
 * somebody is reading as a defect signal.
 */
export function withdrawFeedback(messageId: string, options?: RequestOptions): Promise<void> {
  return requestJson(
    feedbackUrl(messageId),
    { method: 'DELETE' },
    // 204, so there is no body to decode.
    () => undefined,
    options,
  )
}

/** This tenant's own feedback totals. */
export function getFeedbackSummary(
  days?: number,
  options?: RequestOptions,
): Promise<FeedbackAggregate> {
  const query = typeof days === 'number' ? `?days=${days}` : ''
  return requestJson(
    `/v1/feedback/summary${query}`,
    { method: 'GET' },
    decodeFeedbackAggregate,
    options,
  )
}

/** Feedback totals across tenants. Admin only; counts and nothing else. */
export function getAdminFeedbackSummary(
  days?: number,
  options?: RequestOptions,
): Promise<FeedbackAggregate> {
  const query = typeof days === 'number' ? `?days=${days}` : ''
  return requestJson(
    `/v1/admin/feedback/summary${query}`,
    { method: 'GET' },
    decodeFeedbackAggregate,
    options,
  )
}
