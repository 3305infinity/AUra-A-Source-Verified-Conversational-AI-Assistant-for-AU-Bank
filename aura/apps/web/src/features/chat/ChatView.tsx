import type { CalculationInputsWrite } from '@/lib/api/assistantTypes'
import type { Strings } from '@/lib/i18n'

import { Composer } from './Composer'
import { MessageList } from './MessageList'
import { WelcomeScreen } from './WelcomeScreen'
import type { Conversation } from './types'

/**
 * The conversation screen: transcript (or welcome) above, composer below.
 *
 * The composer is pinned outside the scrolling region so it stays reachable
 * while a long answer with expanded citations scrolls behind it.
 *
 * This component owns no state. Everything arrives as props, which is what
 * lets the embeddable widget reuse it against its own smaller shell — see
 * `src/widget/`.
 */
export function ChatView({
  conversation,
  isSending,
  strings,
  notice,
  onSend,
  onCancel,
  onRetry,
  onSubmitCalculation,
}: {
  conversation: Conversation
  isSending: boolean
  strings: Strings
  /**
   * Shown above the composer. Used for the archived-thread case: the server
   * answers 409 to a message in an archived thread, and saying so before the
   * user types is better than letting them write a question and then refusing
   * it.
   */
  notice?: string | null
  onSend: (question: string) => void
  onCancel: () => void
  onRetry: (messageId: string) => void
  onSubmitCalculation: (messageId: string, calculation: CalculationInputsWrite) => void
}) {
  const isEmpty = conversation.messages.length === 0

  return (
    <div className="flex h-full flex-col">
      {isEmpty ? (
        <div className="flex-1 overflow-y-auto">
          <WelcomeScreen strings={strings} onPick={onSend} />
        </div>
      ) : (
        <MessageList
          messages={conversation.messages}
          strings={strings}
          onRetry={onRetry}
          onSubmitCalculation={onSubmitCalculation}
          isSending={isSending}
        />
      )}

      <div className="border-t border-hairline bg-surface-sunken/80 px-4 py-3 backdrop-blur">
        <div className="mx-auto w-full max-w-3xl">
          {notice && (
            <p
              role="status"
              className="mb-2 rounded-lg bg-brand-50 px-3 py-2 text-xs text-brand-800"
            >
              {notice}
            </p>
          )}
          <Composer
            onSend={onSend}
            onCancel={onCancel}
            isSending={isSending}
            strings={strings}
            autoFocus={isEmpty}
          />
        </div>
      </div>
    </div>
  )
}
