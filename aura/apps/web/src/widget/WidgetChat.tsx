import { useState } from 'react'
import { MessageCircle, X } from 'lucide-react'

import { LogoMark } from '@/components/ui/Logo'
import { ChatView } from '@/features/chat/ChatView'
import { useChat } from '@/features/chat/useChat'
import { cn } from '@/lib/cn'
import { stringsFor } from '@/lib/i18n'
import type { Language } from '@/lib/api/types'

/**
 * Widget composition: a launcher and a panel around the shared `ChatView`.
 *
 * This is the proof that the split works — the entire chat experience,
 * including grounded answers, citations and conflicts, comes from the same
 * components the full application uses. Only the shell differs.
 *
 * **Not mounted anywhere.** No entry point imports this. See `README.md` in
 * this directory for the three problems (style isolation, anonymous auth,
 * per-origin CORS) that have to be solved before a widget can ship, none of
 * which are solvable in frontend code.
 */
export function WidgetChat({
  language = 'en',
  className,
}: {
  language?: Language
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const strings = stringsFor(language)
  const chat = useChat(language)

  return (
    <div className={cn('fixed bottom-4 right-4 z-50', className)}>
      {open && (
        <div className="mb-3 flex h-[min(32rem,80vh)] w-[min(24rem,calc(100vw-2rem))] flex-col overflow-hidden rounded-2xl border border-hairline bg-surface-sunken shadow-2xl">
          <header className="flex items-center justify-between border-b border-hairline bg-white px-3 py-2.5">
            <span className="flex items-center gap-2">
              <LogoMark className="h-6 w-6" />
              <span className="text-sm font-semibold text-brand-800">AUra</span>
            </span>
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="Close AUra"
              className="rounded-lg p-1.5 text-ink-subtle hover:bg-brand-50 hover:text-brand-800"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </header>

          <div className="min-h-0 flex-1">
            <ChatView
              conversation={chat.activeConversation}
              isSending={chat.isSending}
              strings={strings}
              onSend={chat.send}
              onCancel={chat.cancel}
              onRetry={chat.retry}
              onSubmitCalculation={chat.submitCalculation}
              language={language}
              compact
            />
          </div>
        </div>
      )}

      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        aria-label={open ? 'Close AUra' : 'Open AUra'}
        className="flex h-14 w-14 items-center justify-center rounded-full bg-brand-800 text-white shadow-lg transition-colors hover:bg-brand-700"
      >
        {open ? (
          <X className="h-5 w-5" aria-hidden="true" />
        ) : (
          <MessageCircle className="h-5 w-5" aria-hidden="true" />
        )}
      </button>
    </div>
  )
}
