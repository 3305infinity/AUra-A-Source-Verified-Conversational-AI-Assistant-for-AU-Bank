import { useCallback, useEffect, useMemo, useRef } from 'react'

import { FollowUpSuggestions } from '@/features/assistant/FollowUpSuggestions'
import { followUpsFor, type FollowUp } from '@/features/assistant/followUps'
import type { AssistantResponse } from '@/lib/api/assistantTypes'
import { SourceSelectionContext } from '@/features/sources/context'
import { collectSources } from '@/features/sources/registry'
import type { CalculationInputsWrite } from '@/lib/api/assistantTypes'
import type { Strings } from '@/lib/i18n'

import { suppliedInputsFor } from './calculationFollowUp'
import { followUpAfter } from './examples'
import { AssistantBubble, UserBubble } from './MessageBubble'
import { isAssistantMessage, type AssistantMessage, type ChatMessage } from './types'

/** Where a sources panel is open, and on which turn. */
export interface SourceSelection {
  messageId: string
  chunkId: string
}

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
/**
 * Offer an example conversation's follow-up after its own first answer.
 *
 * The welcome screen's examples are two-turn demonstrations, and the second
 * turn has to come from somewhere. It cannot come from `followUpsFor`, which
 * only reconstructs suggestions out of fields the response carries -- the
 * follow-up is written alongside the question, not derived from the answer.
 *
 * It is matched on the question that was asked, so it appears exactly once,
 * under the answer to that question. It is offered whatever the answer said:
 * after an abstention, "is a minimum balance required as well?" is precisely
 * what a reader is left wondering, and a demonstration that hides its second
 * turn when the first one abstains is a demonstration arranged to flatter.
 *
 * Nothing is suggested twice: a derived follow-up with the same text wins,
 * because it carries the origin the response justified it with.
 */
function withExampleFollowUp(
  question: string | null | undefined,
  response: AssistantResponse | null,
  derived: FollowUp[],
): FollowUp[] {
  if (!response) return derived
  const example = followUpAfter(question)
  if (!example) return derived

  const already = derived.some(
    (followUp) => followUp.question.trim().toLowerCase() === example.followUp.toLowerCase(),
  )
  if (already) return derived

  return [
    { question: example.followUp, origin: 'Next question in this example', language: example.language },
    ...derived,
  ]
}

export function MessageList({
  messages,
  strings,
  onRetry,
  onSubmitCalculation,
  isSending = false,
  selectedSource = null,
  onSelectSource,
  onAsk,
}: {
  messages: ChatMessage[]
  strings: Strings
  onRetry: (messageId: string) => void
  onSubmitCalculation: (messageId: string, calculation: CalculationInputsWrite) => void
  isSending?: boolean
  selectedSource?: SourceSelection | null
  /**
   * Omitted by the widget shell, which has no room for a sources column. Its
   * absence is what makes citation markers fall back to the inline
   * disclosure instead of becoming dead buttons.
   */
  onSelectSource?: (selection: SourceSelection) => void
  /** Submits a follow-up suggestion through the normal send path. */
  onAsk?: (question: string) => void
}) {
  // One citation registry per assistant turn. Numbering is per-answer, so a
  // marker [2] always means the second distinct source *of that answer* — not
  // the second source in the thread.
  const registries = useMemo(() => {
    const map = new Map<string, ReturnType<typeof collectSources>>()
    for (const message of messages) {
      if (message.role === 'assistant') {
        map.set(message.id, collectSources((message as AssistantMessage).response))
      }
    }
    return map
  }, [messages])

  // Follow-ups belong to the newest completed turn only.
  const lastAssistantId = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      const message = messages[i]
      if (message && isAssistantMessage(message) && message.status === 'complete') {
        return message.id
      }
    }
    return null
  }, [messages])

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
        {messages.map((message, index) => {
          if (message.role === 'user') {
            return (
              <UserBubble
                key={message.id}
                message={message}
                label={strings.you}
                suppliedInputs={suppliedInputsFor(messages, index)}
              />
            )
          }

          const bubble = (
            <>
              <AssistantBubble
                message={message}
                strings={strings}
                onRetry={onRetry}
                onSubmitCalculation={onSubmitCalculation}
                isSending={isSending}
              />
              {onAsk && message.id === lastAssistantId && (
                <FollowUpSuggestions
                  followUps={withExampleFollowUp(
                    message.question,
                    message.response,
                    followUpsFor(message.response),
                  )}
                  onAsk={onAsk}
                  disabled={isSending}
                  label={strings.followUpsLabel}
                />
              )}
            </>
          )

          if (!onSelectSource) return <div key={message.id}>{bubble}</div>

          const entries = registries.get(message.id) ?? []
          return (
            <SourceSelectionContext.Provider
              key={message.id}
              value={{
                indexOf: (chunkId) =>
                  entries.find((entry) => entry.key === chunkId)?.index ?? null,
                select: (chunkId) => onSelectSource({ messageId: message.id, chunkId }),
                selectedKey:
                  selectedSource?.messageId === message.id ? selectedSource.chunkId : null,
              }}
            >
              {bubble}
            </SourceSelectionContext.Provider>
          )
        })}
        <div ref={endRef} />
      </div>
    </div>
  )
}
