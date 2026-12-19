/**
 * Answer feedback.
 *
 * Deliberately small. Feedback is a free-text field attached to a banking
 * answer, which makes it the easiest place in the product for a user to type
 * something that must never be stored — an OTP, a card number, an account
 * number pasted along with "this is wrong for my account". The server screens
 * the comment before writing it and refuses the submission rather than
 * redacting it silently, so the client's job is to show that refusal, not to
 * work around it.
 *
 * There is no `ownerId` and no `userId` here. Tenant identity comes from the
 * verified token.
 */

/** Helpful or not. Deliberately binary: a five-star scale over a banking
 *  answer invites a judgement of tone, and tone is not what needs measuring. */
export type FeedbackRating = 'helpful' | 'not_helpful'

/**
 * Why an answer was not helpful. Optional — a user who just wants to register
 * dissatisfaction should not be made to categorise it first.
 *
 * The values match the backend enum exactly. They are the categories that map
 * onto something actionable: each one points at a different part of the
 * pipeline.
 */
export type FeedbackReason =
  | 'incorrect_answer'
  | 'missing_information'
  | 'irrelevant_result'
  | 'incorrect_citation'
  | 'wrong_language'
  | 'other'

export interface FeedbackWrite {
  rating: FeedbackRating
  reason?: FeedbackReason
  comment?: string
}

export interface Feedback {
  id: string
  messageId: string
  conversationId: string
  rating: FeedbackRating
  reason: FeedbackReason | null
  comment: string | null
  /**
   * What the answer looked like when it was judged, snapshotted rather than
   * joined. A later re-crawl can change what the cited source says; it must
   * not change the record of what the user was complaining about.
   */
  answerStatus: string | null
  answerIntent: string | null
  answerLanguage: string | null
  citedSourceVersionIds: string[] | null
  withdrawnAt: string | null
  createdAt: string
  updatedAt: string
}

export interface FeedbackReasonCounts {
  incorrect_answer: number
  missing_information: number
  irrelevant_result: number
  incorrect_citation: number
  wrong_language: number
  other: number
}

export interface FeedbackAggregate {
  since: string
  total: number
  helpful: number
  notHelpful: number
  /** `null` for an empty window — not 0, which would read as "nobody found
   *  anything helpful" rather than "nobody said anything". */
  helpfulRate: number | null
  byReason: FeedbackReasonCounts
}

/** The maximum the server accepts. Enforced here too, so the user sees the
 *  limit while typing instead of after a 422. */
export const MAX_COMMENT_LENGTH = 1000
