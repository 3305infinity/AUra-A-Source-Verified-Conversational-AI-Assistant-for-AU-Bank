import { LogoMark } from '@/components/ui/Logo'
import { TypingDots } from '@/components/ui/Spinner'
import { AssistantCard } from '@/features/assistant/AssistantCard'
import { AnswerFeedback } from '@/features/feedback/AnswerFeedback'
import type { CalculationInputsWrite } from '@/lib/api/assistantTypes'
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
export function UserBubble({ message, label }: { message: UserMessage; label: string }) {
  return (
    <div className="flex justify-end">
      <div className="max-w-[min(42rem,85%)]">
        <p className="mb-1 text-right text-[0.6875rem] font-medium text-ink-subtle">{label}</p>
        <div className="rounded-bubble rounded-tr-sm bg-brand-800 px-4 py-2.5">
          <p className="whitespace-pre-wrap text-[0.9375rem] leading-6 text-white">
            {message.text}
          </p>
        </div>
      </div>
    </div>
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

          {/* A stored answer whose payload no longer matches the current
              response shape. The prose is still exactly what the user was
              shown, so it is rendered rather than leaving an empty bubble
              where an answer used to be. */}
          {message.status === 'complete' && !message.response && message.text && (
            <p className="whitespace-pre-wrap text-[0.9375rem] leading-6 text-ink">
              {message.text}
            </p>
          )}

          {message.status === 'complete' && message.response && (
            <AssistantCard
              response={message.response}
              requestedLanguage={message.requestedLanguage}
              isSending={isSending}
              onSubmitCalculation={(calculation) =>
                onSubmitCalculation(message.id, calculation)
              }
            />
          )}

          {/* Feedback is keyed on a stored message id, so it appears only once
              the turn has actually been persisted. Until the server replies,
              `id` is a client-generated placeholder and `clientMessageId` is
              still set — offering the control then would hand the user a
              button whose request is guaranteed to 404. */}
          {message.status === 'complete' && message.clientMessageId === null && (
            <AnswerFeedback messageId={message.id} strings={strings} />
          )}
        </div>
      </div>
    </div>
  )
}
