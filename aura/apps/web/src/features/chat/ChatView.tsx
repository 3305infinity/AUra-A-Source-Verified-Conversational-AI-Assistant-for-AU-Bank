import { useCallback, useEffect, useMemo, useState } from 'react'
import { BookOpen } from 'lucide-react'

import { SourcesPanel } from '@/features/sources/SourcesPanel'
import { collectSources } from '@/features/sources/registry'
import type { CalculationInputsWrite } from '@/lib/api/assistantTypes'
import type { Language } from '@/lib/api/types'
import type { Strings } from '@/lib/i18n'

import { Composer } from './Composer'
import { MessageList, type SourceSelection } from './MessageList'
import { WelcomeScreen } from './WelcomeScreen'
import { isAssistantMessage, type Conversation } from './types'

/** Above this the sources panel is a column; below it, a bottom sheet. */
const SOURCES_COLUMN_BREAKPOINT = 1280

/** Tracks the sources breakpoint, so layout is a decision rather than a class. */
function useIsWide(): boolean {
  const [isWide, setIsWide] = useState(
    () =>
      typeof window !== 'undefined' &&
      window.matchMedia(`(min-width: ${SOURCES_COLUMN_BREAKPOINT}px)`).matches,
  )

  useEffect(() => {
    const query = window.matchMedia(`(min-width: ${SOURCES_COLUMN_BREAKPOINT}px)`)
    const sync = (event: MediaQueryListEvent | MediaQueryList) => setIsWide(event.matches)
    sync(query)
    query.addEventListener('change', sync)
    return () => query.removeEventListener('change', sync)
  }, [])

  return isWide
}

/**
 * The conversation screen: transcript and composer on the left, the sources
 * behind the current answer on the right.
 *
 * ## Why the sources get their own column
 *
 * Citations used to be reachable only by expanding a disclosure under each
 * claim, which meant comparing two sources required opening both and
 * scrolling between them. A persistent column keeps the document a figure came
 * from visible *while* the figure is on screen — which is the whole claim this
 * product makes about itself.
 *
 * Below 1024px there is no room for a column, so the same panel becomes a
 * bottom sheet opened from a button that carries the source count.
 *
 * This component owns the selection but no chat state. Everything else arrives
 * as props, which is what lets the embeddable widget reuse `MessageList`
 * against its own smaller shell without a sources column at all — see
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
  language = 'en',
  onLanguageChange,
  compact = false,
}: {
  conversation: Conversation
  isSending: boolean
  strings: Strings
  language?: Language
  onLanguageChange?: (language: Language) => void
  /**
   * Forces the sheet layout regardless of viewport.
   *
   * The widget panel is narrow even on a large monitor, so the breakpoint —
   * which measures the *window* — would otherwise put a 22rem sources column
   * inside a 24rem panel and leave no room for the conversation.
   */
  compact?: boolean
  /**
   * Shown above the composer. Used for the archived-thread case: the server
   * answers 409 to a message in an archived thread, and saying so before the
   * user types is better than letting them write a question and then refusing
   * it.
   */
  notice?: string | null
  /** The optional language applies to this turn and is set as the interface language. */
  onSend: (question: string, language?: Language) => void
  onCancel: () => void
  onRetry: (messageId: string) => void
  onSubmitCalculation: (messageId: string, calculation: CalculationInputsWrite) => void
}) {
  const isEmpty = conversation.messages.length === 0
  const [selected, setSelected] = useState<SourceSelection | null>(null)
  const [sheetOpen, setSheetOpen] = useState(false)
  const isWide = useIsWide() && !compact

  // Switching threads must not leave the previous thread's sources on screen.
  // Keyed on the conversation id rather than on message identity, so a new
  // turn in the *same* thread does not clear a source the reader is studying.
  useEffect(() => {
    setSelected(null)
    setSheetOpen(false)
  }, [conversation.id])

  /**
   * Which turn the panel describes: the one the reader clicked into, else the
   * newest turn that actually has sources. Falling back to the newest means
   * the panel is populated the moment an answer lands, without a click.
   */
  const panelMessage = useMemo(() => {
    const assistantTurns = conversation.messages.filter(isAssistantMessage)
    if (selected) {
      const picked = assistantTurns.find((message) => message.id === selected.messageId)
      if (picked) return picked
    }
    for (let i = assistantTurns.length - 1; i >= 0; i -= 1) {
      const turn = assistantTurns[i]
      if (turn && collectSources(turn.response).length > 0) return turn
    }
    return null
  }, [conversation.messages, selected])

  const sources = useMemo(() => collectSources(panelMessage?.response ?? null), [panelMessage])

  // A selection from a turn the panel is no longer showing must not highlight
  // an unrelated source that happens to share the position.
  const selectedKey =
    selected && panelMessage && selected.messageId === panelMessage.id ? selected.chunkId : null

  const handleSelectSource = useCallback(
    (selection: SourceSelection) => {
      setSelected(selection)
      // Only raise the sheet where the sheet is the panel. On a wide screen
      // the column is already showing the source, and opening a modal over it
      // would hide the answer the reader is checking it against.
      if (!isWide) setSheetOpen(true)
    },
    [isWide],
  )

  const handleSelectInPanel = useCallback(
    (chunkId: string) => {
      if (panelMessage) setSelected({ messageId: panelMessage.id, chunkId })
    },
    [panelMessage],
  )

  // Escape closes the sheet, as a dialog should.
  useEffect(() => {
    if (!sheetOpen) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setSheetOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [sheetOpen])

  return (
    <div className="flex h-full min-h-0">
      {/* --- conversation column ------------------------------------------ */}
      <div className="flex h-full min-w-0 flex-1 flex-col">
        {isEmpty ? (
          <div className="flex-1 overflow-y-auto">
            <WelcomeScreen
              strings={strings}
              onPick={onSend}
              language={language}
              onLanguageChange={onLanguageChange}
            />
          </div>
        ) : (
          <MessageList
            messages={conversation.messages}
            strings={strings}
            onRetry={onRetry}
            onSubmitCalculation={onSubmitCalculation}
            isSending={isSending}
            selectedSource={selected}
            onSelectSource={handleSelectSource}
            onAsk={onSend}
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

            {/* Sheet trigger. Hidden on desktop, where the column is already
                visible, and hidden with no sources, where it would open an
                empty sheet. */}
            {sources.length > 0 && !isWide && (
              <button
                type="button"
                onClick={() => setSheetOpen(true)}
                aria-expanded={sheetOpen}
                className="mb-2 inline-flex items-center gap-1.5 rounded-lg border border-hairline bg-white px-3 py-1.5 text-xs font-medium text-brand-800 transition-colors hover:bg-brand-50"
              >
                <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
                {strings.sources} ({sources.length})
              </button>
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

      {/* --- sources column (desktop) -------------------------------------
          Mounted only on a wide viewport rather than hidden with a utility
          class. Rendering both and letting CSS pick leaves two landmarks
          called "Sources" in the accessibility tree, and a screen reader
          announces the one it cannot reach. */}
      {isWide && (
        <div className="w-[22rem] shrink-0">
          <SourcesPanel
            sources={sources}
            selectedKey={selectedKey}
            onSelect={handleSelectInPanel}
            emptyHint={strings.sourcesEmptyHint}
          />
        </div>
      )}

      {/* --- sources sheet (tablet and phone) ----------------------------- */}
      {!isWide && sheetOpen && (
        <div className="fixed inset-0 z-40">
          <button
            type="button"
            aria-label={strings.closeSources}
            onClick={() => setSheetOpen(false)}
            className="absolute inset-0 bg-ink/40 backdrop-blur-[1px]"
          />
          <div
            role="dialog"
            aria-modal="true"
            aria-label={strings.sources}
            className="absolute inset-x-0 bottom-0 h-[70vh] overflow-hidden rounded-t-2xl bg-white shadow-2xl"
          >
            <SourcesPanel
              sources={sources}
              selectedKey={selectedKey}
              onSelect={handleSelectInPanel}
              onClose={() => setSheetOpen(false)}
              emptyHint={strings.sourcesEmptyHint}
            />
          </div>
        </div>
      )}
    </div>
  )
}
