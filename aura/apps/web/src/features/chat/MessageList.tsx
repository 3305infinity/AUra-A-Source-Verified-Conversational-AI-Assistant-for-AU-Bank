import { useCallback, useEffect, useRef } from 'react'

import type { CalculationInputsWrite } from '@/lib/api/assistantTypes'
import type { Strings } from '@/lib/i18n'

import { AssistantBubble, UserBubble } from './MessageBubble'
import type { ChatMessage } from './types'

/** How close to the bottom still counts as "following the conversation". */
const FOLLOW_THRESHOLD_PX = 160

/**
 * The transcript.
 *
 * ## Auto-scroll
 *
 * Two rules, because two different things make this list grow:
 *
 * 1. **A new turn** always scrolls. The user just pressed send; not showing
 *    them their own message would be absurd.
 * 2. **Growth inside an existing turn** — a pending bubble resolving into a
 *    long answer, a citation panel opening — scrolls only if the reader was
 *    following the bottom *before* the content changed.
 *
 * The "before" is the subtle part. Measuring `scrollHeight - scrollTop -
 * clientHeight` inside the effect reads the container *after* React has
 * committed the taller content, so a reader sitting at the bottom waiting for
 * an answer measures as far from it the instant that answer arrives — and the
 * view stays pinned to the top of a reply whose end they cannot see. So the
 * following state is tracked by a scroll listener and remembered, rather than
 * recomputed at the moment it has already gone stale.
 */
export function MessageList({
  messages,
  strings,
  onRetry,
  onSubmitCalculation,
  isSending = false,
}: {
  messages: ChatMessage[]
  strings: Strings
  onRetry: (messageId: string) => void
  onSubmitCalculation: (messageId: string, calculation: CalculationInputsWrite) => void
  isSending?: boolean
}) {
  const endRef = useRef<HTMLDivElement>(null)
  const containerRef = useRef<HTMLDivElement>(null)
  const previousCountRef = useRef(messages.length)
  // Starts true: a freshly opened conversation is at the bottom by definition.
  const followingRef = useRef(true)

  const handleScroll = useCallback(() => {
    const container = containerRef.current
    if (!container) return
    const distance = container.scrollHeight - container.scrollTop - container.clientHeight
    followingRef.current = distance < FOLLOW_THRESHOLD_PX
  }, [])

  useEffect(() => {
    const isNewTurn = messages.length > previousCountRef.current
    previousCountRef.current = messages.length

    if (isNewTurn || followingRef.current) {
      endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
      // A new turn re-attaches the reader to the bottom, so growth within that
      // turn keeps following until they scroll away themselves.
      followingRef.current = true
    }
  }, [messages])

  return (
    <div ref={containerRef} onScroll={handleScroll} className="flex-1 overflow-y-auto">
      <div
        className="mx-auto w-full max-w-3xl space-y-6 px-4 py-6"
        role="log"
        aria-live="polite"
        aria-label="Conversation"
      >
        {messages.map((message) =>
          message.role === 'user' ? (
            <UserBubble key={message.id} message={message} label={strings.you} />
          ) : (
            <AssistantBubble
              key={message.id}
              message={message}
              strings={strings}
              onRetry={onRetry}
              onSubmitCalculation={onSubmitCalculation}
              isSending={isSending}
            />
          ),
        )}
        <div ref={endRef} />
      </div>
    </div>
  )
}
