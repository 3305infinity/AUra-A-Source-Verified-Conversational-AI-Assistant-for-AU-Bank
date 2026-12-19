/**
 * "Was this answer helpful?", under a stored answer.
 *
 * Three decisions worth knowing about.
 *
 * **It only appears on stored turns.** Feedback is keyed on a message id, and
 * a turn that has not been persisted has none. Rendering the control on a
 * pending or failed turn would offer an action that cannot succeed.
 *
 * **The comment box warns before it is used, not after.** This box sits
 * directly under a banking answer, which makes it the likeliest place in the
 * product for someone to type "this is wrong, my OTP was 448190". The server
 * screens the comment and refuses the whole submission rather than redacting
 * it — so the hint is shown while they type, and the refusal keeps the text in
 * the box for them to edit instead of discarding what they wrote.
 *
 * **It says what feedback is for.** A user who marks an answer wrong may
 * reasonably assume they have corrected it. They have not: feedback is read by
 * people and never becomes banking content or training data on its own. Saying
 * so is the difference between a signal and a false promise.
 */
import { useCallback, useEffect, useState } from 'react'
import { ThumbsDown, ThumbsUp } from 'lucide-react'

import { getFeedback, submitFeedback, withdrawFeedback } from '@/lib/api/feedback'
import { MAX_COMMENT_LENGTH, type FeedbackReason } from '@/lib/api/feedbackTypes'
import { AuraApiError } from '@/lib/api/errors'
import type { Strings } from '@/lib/i18n'

type Phase = 'idle' | 'rating' | 'detail' | 'saved' | 'withdrawn'

interface Props {
  messageId: string
  strings: Strings
}

function reasonOptions(strings: Strings): { value: FeedbackReason; label: string }[] {
  return [
    { value: 'incorrect_answer', label: strings.feedbackReasonIncorrect },
    { value: 'missing_information', label: strings.feedbackReasonMissing },
    { value: 'irrelevant_result', label: strings.feedbackReasonIrrelevant },
    { value: 'incorrect_citation', label: strings.feedbackReasonCitation },
    { value: 'wrong_language', label: strings.feedbackReasonLanguage },
    { value: 'other', label: strings.feedbackReasonOther },
  ]
}

export function AnswerFeedback({ messageId, strings }: Props) {
  const [phase, setPhase] = useState<Phase>('idle')
  const [reason, setReason] = useState<FeedbackReason | ''>('')
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Feedback already given on this answer, from an earlier session. Without
  // this a returning user is asked a question they have already answered, and
  // would have no way to see or change what they said.
  useEffect(() => {
    let cancelled = false
    getFeedback(messageId)
      .then((existing) => {
        if (cancelled || existing.withdrawnAt) return
        setReason(existing.reason ?? '')
        setComment(existing.comment ?? '')
        setPhase('saved')
      })
      .catch(() => {
        // A 404 is the ordinary case: no feedback yet. Nothing to show, and
        // nothing worth telling the user about.
      })
    return () => {
      cancelled = true
    }
  }, [messageId])

  const send = useCallback(
    async (rating: 'helpful' | 'not_helpful', withDetail: boolean) => {
      setBusy(true)
      setError(null)
      try {
        await submitFeedback(messageId, {
          rating,
          ...(withDetail && reason ? { reason } : {}),
          ...(withDetail && comment.trim() ? { comment: comment.trim() } : {}),
        })
        setPhase('saved')
      } catch (caught) {
        // The server's message is shown as-is. On a refused comment it names
        // what kind of credential was found without ever echoing the value,
        // and it is more useful than anything this component could invent.
        setError(
          caught instanceof AuraApiError ? caught.message : strings.feedbackFailed,
        )
      } finally {
        setBusy(false)
      }
    },
    [comment, messageId, reason, strings.feedbackFailed],
  )

  const withdraw = useCallback(async () => {
    setBusy(true)
    setError(null)
    try {
      await withdrawFeedback(messageId)
      setReason('')
      setComment('')
      setPhase('withdrawn')
    } catch (caught) {
      setError(caught instanceof AuraApiError ? caught.message : strings.feedbackFailed)
    } finally {
      setBusy(false)
    }
  }, [messageId, strings.feedbackFailed])

  if (phase === 'saved') {
    return (
      <div className="mt-3 border-t border-hairline pt-3">
        <p className="text-[0.75rem] text-ink-subtle">
          {strings.feedbackThanks}{' '}
          <button
            type="button"
            onClick={withdraw}
            disabled={busy}
            className="underline underline-offset-2 hover:text-ink disabled:opacity-50"
          >
            {strings.feedbackWithdraw}
          </button>
        </p>
        <p className="mt-1 text-[0.6875rem] text-ink-subtle">{strings.feedbackNotTraining}</p>
        {error && <p className="mt-1 text-[0.75rem] text-danger">{error}</p>}
      </div>
    )
  }

  return (
    <div className="mt-3 border-t border-hairline pt-3">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-[0.75rem] text-ink-subtle">
          {phase === 'withdrawn' ? strings.feedbackWithdrawn : strings.feedbackPrompt}
        </p>

        <button
          type="button"
          onClick={() => void send('helpful', false)}
          disabled={busy}
          aria-label={strings.feedbackHelpful}
          className="inline-flex items-center gap-1 rounded-full border border-hairline px-2.5 py-1 text-[0.75rem] text-ink-subtle transition hover:border-brand-800 hover:text-ink disabled:opacity-50"
        >
          <ThumbsUp className="h-3.5 w-3.5" aria-hidden="true" />
          {strings.feedbackHelpful}
        </button>

        <button
          type="button"
          onClick={() => setPhase('detail')}
          disabled={busy}
          aria-label={strings.feedbackNotHelpful}
          className="inline-flex items-center gap-1 rounded-full border border-hairline px-2.5 py-1 text-[0.75rem] text-ink-subtle transition hover:border-brand-800 hover:text-ink disabled:opacity-50"
        >
          <ThumbsDown className="h-3.5 w-3.5" aria-hidden="true" />
          {strings.feedbackNotHelpful}
        </button>
      </div>

      {phase === 'detail' && (
        <div className="mt-3 space-y-2">
          <fieldset>
            <legend className="text-[0.75rem] text-ink-subtle">
              {strings.feedbackReasonPrompt}
            </legend>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {reasonOptions(strings).map((option) => (
                <button
                  key={option.value}
                  type="button"
                  aria-pressed={reason === option.value}
                  onClick={() =>
                    setReason((current) => (current === option.value ? '' : option.value))
                  }
                  className={`rounded-full border px-2.5 py-1 text-[0.75rem] transition ${
                    reason === option.value
                      ? 'border-brand-800 bg-brand-50 text-brand-800'
                      : 'border-hairline text-ink-subtle hover:text-ink'
                  }`}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </fieldset>

          <div>
            <label
              htmlFor={`feedback-comment-${messageId}`}
              className="text-[0.75rem] text-ink-subtle"
            >
              {strings.feedbackCommentLabel}
            </label>
            <textarea
              id={`feedback-comment-${messageId}`}
              value={comment}
              onChange={(event) => setComment(event.target.value)}
              maxLength={MAX_COMMENT_LENGTH}
              rows={3}
              aria-describedby={`feedback-hint-${messageId}`}
              className="mt-1 w-full rounded-lg border border-hairline px-2.5 py-2 text-[0.8125rem] text-ink focus:border-brand-800 focus:outline-none"
            />
            <p id={`feedback-hint-${messageId}`} className="mt-1 text-[0.6875rem] text-ink-subtle">
              {strings.feedbackCommentHint}
            </p>
          </div>

          {error && <p className="text-[0.75rem] text-danger">{error}</p>}

          <button
            type="button"
            onClick={() => void send('not_helpful', true)}
            disabled={busy}
            className="rounded-full bg-brand-800 px-3 py-1.5 text-[0.75rem] font-medium text-white transition hover:bg-brand-900 disabled:opacity-50"
          >
            {busy ? strings.feedbackSubmitting : strings.feedbackSubmit}
          </button>
        </div>
      )}

      {error && phase !== 'detail' && (
        <p className="mt-1 text-[0.75rem] text-danger">{error}</p>
      )}
    </div>
  )
}
