import { LogoMark } from '@/components/ui/Logo'
import { TypingDots } from '@/components/ui/Spinner'
import { AssistantCard } from '@/features/assistant/AssistantCard'
import { AnswerFeedback } from '@/features/feedback/AnswerFeedback'
import type { CalculationInputs, CalculationInputsWrite } from '@/lib/api/assistantTypes'
import { formatIndianDecimal, formatRupees } from '@/lib/money'
import type { Strings } from '@/lib/i18n'

import { MessageError } from './MessageError'
import type { AssistantMessage, UserMessage } from './types'

/**
 * The user's turn.
 *
 * Right-aligned, purple, and plain text — never markdown. Rendering the user's
 * own input as markdown would let a pasted banking document reformat the
 * conversation, and there is nothing to gain from it.
 */
export function UserBubble({
  message,
  label,
  suppliedInputs = null,
}: {
  message: UserMessage
  label: string
  /**
   * Figures this turn supplied to an earlier `needs_input` prompt.
   *
   * Present only on a calculation follow-up. Answering such a prompt resends
   * the original question, so without this the bubble reads as the user
   * asking the same thing twice and the values they actually typed appear in
   * no user turn at all. See `calculationFollowUp.ts`.
   */
  suppliedInputs?: CalculationInputs | null
}) {
  return (
    <div className="flex justify-end">
      <div className="max-w-[min(42rem,85%)]">
        <p className="mb-1 text-right text-[0.6875rem] font-medium text-ink-subtle">{label}</p>
        <div className="rounded-bubble rounded-tr-sm bg-brand-800 px-4 py-2.5">
          <p className="whitespace-pre-wrap text-[0.9375rem] leading-6 text-white">
            {message.text}
          </p>
          {suppliedInputs && <SuppliedValues inputs={suppliedInputs} />}
        </div>
      </div>
    </div>
  )
}

/**
 * The values a user handed to a calculation prompt, read back from the
 * response that received them.
 *
 * Every line is omitted when the server recorded no value for it. Nothing is
 * defaulted and nothing is composed: an absent figure means the calculation
 * did not get one, and inventing a plausible rate here would be exactly the
 * failure the `needs_input` prompt exists to avoid.
 */
function SuppliedValues({ inputs }: { inputs: CalculationInputs }) {
  const rows: Array<[string, string]> = []
  // Grouped for reading, never parsed to a number. See `lib/money.ts`.
  if (inputs.principal !== null) rows.push(['Principal', formatRupees(inputs.principal)])
  if (inputs.annual_rate_percent !== null) {
    rows.push(['Annual rate', `${formatIndianDecimal(inputs.annual_rate_percent)}%`])
  }
  if (inputs.tenure_months !== null) {
    rows.push(['Tenure', `${inputs.tenure_months} months`])
  }
  if (rows.length === 0) return null

  return (
    <dl
      className="mt-2 border-t border-white/20 pt-2 text-[0.8125rem] leading-5 text-white/85"
      data-testid="supplied-calculation-inputs"
    >
      <p className="mb-1 text-[0.6875rem] uppercase tracking-wide text-white/60">
        Values you supplied
      </p>
      {rows.map(([name, value]) => (
        <div key={name} className="flex justify-between gap-4">
          <dt>{name}</dt>
          <dd className="font-medium tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

/**
 * An answer that has been withdrawn because its evidence left the corpus.
 *
 * Deliberately not styled as an error. Nothing failed: the answer was given,
 * it is still in the transcript, and what changed is that AUra can no longer
 * show it as current. The muted, bordered treatment says "this turn is not an
 * answer" without claiming a fault that did not occur.
 */
function WithdrawnNotice({ text }: { text: string }) {
  return (
    <div
      className="rounded-md border border-dashed border-hairline bg-surface-muted px-3 py-2.5"
      data-testid="evidence-withdrawn"
    >
      <p className="mb-1 text-[0.6875rem] font-semibold uppercase tracking-wide text-ink-subtle">
        Answer withdrawn
      </p>
      <p className="whitespace-pre-wrap text-[0.875rem] leading-6 text-ink-subtle">{text}</p>
    </div>
  )
}

/**
 * Some claims were dropped and the rest are still grounded.
 *
 * The count is stated rather than absorbed: a shortened answer that gives no
 * sign of being shortened reads as the whole of what was found, which is a
 * more misleading thing to show than the omission itself.
 */
function PartialNotice({ count }: { count: number }) {
  return (
    <p
      className="mb-3 rounded-md border border-hairline bg-surface-muted px-3 py-2 text-[0.8125rem] leading-5 text-ink-subtle"
      data-testid="evidence-partially-withheld"
    >
      {count === 1
        ? '1 statement has been withdrawn from this answer because its source is no longer in the authorised corpus.'
        : `${count} statements have been withdrawn from this answer because their sources are no longer in the authorised corpus.`}
    </p>
  )
}

/** AUra's turn: pending, answered, failed or cancelled. */
export function AssistantBubble({
  message,
  strings,
  onRetry,
  onSubmitCalculation,
  isSending = false,
}: {
  message: AssistantMessage
  strings: Strings
  onRetry: (messageId: string) => void
  onSubmitCalculation: (messageId: string, calculation: CalculationInputsWrite) => void
  isSending?: boolean
}) {
  const withheld = message.evidenceStatus === 'withheld'
  return (
    <div className="flex gap-3">
      <LogoMark className="mt-0.5 h-7 w-7 shrink-0" />

      <div className="min-w-0 flex-1">
        <p className="mb-1 text-[0.6875rem] font-medium text-ink-subtle">{strings.assistant}</p>

        <div className="rounded-bubble rounded-tl-sm border border-hairline bg-white px-4 py-3.5 shadow-[0_1px_2px_rgba(22,19,26,0.04)]">
          {message.status === 'pending' && <TypingDots label={strings.thinking} />}

          {message.status === 'cancelled' && (
            <p className="text-sm italic text-ink-subtle">Stopped before an answer arrived.</p>
          )}

          {message.status === 'error' && message.error && (
            <MessageError
              error={message.error}
              onRetry={() => onRetry(message.id)}
              retryLabel={strings.retry}
            />
          )}

          {/* An answer the server will no longer stand behind: its sources
              left the authorised corpus between the turn and this read. It
              gets its own treatment rather than falling through to the plain
              prose branch below, because the one thing that must not happen
              is a withdrawn answer that still looks like an answer. */}
          {message.status === 'complete' && withheld && (
            <WithdrawnNotice text={message.text} />
          )}

          {/* A stored answer whose payload no longer matches the current
              response shape. The prose is still exactly what the user was
              shown, so it is rendered rather than leaving an empty bubble
              where an answer used to be. */}
          {message.status === 'complete' && !withheld && !message.response && message.text && (
            <p className="whitespace-pre-wrap text-[0.9375rem] leading-6 text-ink">
              {message.text}
            </p>
          )}

          {message.status === 'complete' && !withheld && message.response && (
            <>
              {message.evidenceStatus === 'partially_withheld' && (
                <PartialNotice count={message.withheldClaims} />
              )}
              <AssistantCard
                response={message.response}
                requestedLanguage={message.requestedLanguage}
                isSending={isSending}
                onSubmitCalculation={(calculation) =>
                  onSubmitCalculation(message.id, calculation)
                }
              />
            </>
          )}

          {/* Feedback is keyed on a stored message id, so it appears only once
              the turn has actually been persisted. Until the server replies,
              `id` is a client-generated placeholder and `clientMessageId` is
              still set — offering the control then would hand the user a
              button whose request is guaranteed to 404.

              A withheld turn is also excluded: there is no answer left to
              rate, and a thumbs-up on a withdrawn one would be recorded as
              feedback on content nobody can read. */}
          {message.status === 'complete' && !withheld && message.clientMessageId === null && (
            <AnswerFeedback messageId={message.id} strings={strings} />
          )}
        </div>
      </div>
    </div>
  )
}
