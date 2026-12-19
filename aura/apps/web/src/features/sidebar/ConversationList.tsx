/**
 * The thread list, with its lifecycle controls.
 *
 * ## Archive is the default, delete is not
 *
 * The prominent control archives. A conversation is a record of what the bank
 * told someone, and the cost of an accidental archive is an extra click while
 * the cost of an accidental delete is unrecoverable. Permanent deletion is
 * offered only inside the archived view, and only behind a confirmation that
 * names the thread — because a user who asks for their history to be destroyed
 * is entitled to that, and a soft delete would not honour the request.
 *
 * ## Why the row is a button containing no buttons
 *
 * The controls sit *beside* the row rather than inside it. Nesting an
 * interactive element inside another is invalid HTML and makes the inner one
 * unreachable for some assistive technology.
 */
import { useEffect, useRef, useState } from 'react'
import { Archive, Check, MessageSquare, Pencil, RotateCcw, Trash2, X } from 'lucide-react'

import { Spinner } from '@/components/ui/Spinner'
import type { Conversation } from '@/features/chat/types'
import type { LoadState } from '@/features/chat/useChat'
import { cn } from '@/lib/cn'
import { formatRelative } from '@/lib/format'
import type { Strings } from '@/lib/i18n'

export function ConversationList({
  conversations,
  activeId,
  state,
  errorMessage,
  showArchived,
  strings,
  onSelect,
  onRename,
  onArchive,
  onRestore,
  onDelete,
  onRetry,
}: {
  conversations: Conversation[]
  activeId: string
  state: LoadState
  errorMessage: string | null
  showArchived: boolean
  strings: Strings
  onSelect: (id: string) => void
  onRename: (id: string, title: string) => void
  onArchive: (id: string) => void
  onRestore: (id: string) => void
  onDelete: (id: string) => void
  onRetry: () => void
}) {
  const [editingId, setEditingId] = useState<string | null>(null)

  if (state === 'loading') {
    return (
      <p
        className="flex items-center gap-2 px-2 py-1.5 text-xs text-ink-subtle"
        role="status"
        aria-live="polite"
      >
        <Spinner className="h-3.5 w-3.5" />
        {strings.loadingConversations}
      </p>
    )
  }

  if (state === 'error') {
    return (
      <div className="px-2 py-1.5" role="alert">
        <p className="text-xs text-conflict">{strings.conversationsFailed}</p>
        {/* The server's own words, when it gave any. */}
        {errorMessage && <p className="mt-0.5 text-[0.6875rem] text-ink-subtle">{errorMessage}</p>}
        <button
          type="button"
          onClick={onRetry}
          className="mt-1.5 rounded px-1 text-[0.6875rem] font-medium text-brand-700 underline-offset-2 hover:underline"
        >
          {strings.retry}
        </button>
      </div>
    )
  }

  if (conversations.length === 0) {
    return (
      <p className="px-2 py-1.5 text-xs text-ink-subtle">
        {showArchived ? strings.noArchivedConversations : strings.noConversations}
      </p>
    )
  }

  return (
    <ul className="space-y-0.5">
      {conversations.map((conversation) => (
        <li key={conversation.id} className="group/item relative">
          {editingId === conversation.id ? (
            <RenameForm
              conversation={conversation}
              strings={strings}
              onDone={() => setEditingId(null)}
              onRename={onRename}
            />
          ) : (
            <>
              <button
                type="button"
                onClick={() => onSelect(conversation.id)}
                aria-current={conversation.id === activeId ? 'true' : undefined}
                className={cn(
                  'flex w-full items-start gap-2 rounded-lg py-2 pl-2 pr-16 text-left transition-colors',
                  conversation.id === activeId
                    ? 'bg-brand-50 text-brand-800'
                    : 'text-ink-muted hover:bg-surface-sunken',
                )}
              >
                <MessageSquare
                  className={cn(
                    'mt-0.5 h-3.5 w-3.5 shrink-0',
                    conversation.id === activeId ? 'text-brand-600' : 'text-ink-subtle',
                  )}
                  aria-hidden="true"
                />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs font-medium">{conversation.title}</span>
                  <span className="mt-0.5 block text-[0.6875rem] text-ink-subtle">
                    {formatRelative(conversation.updatedAt)}
                  </span>
                </span>
              </button>

              <span className="absolute right-1.5 top-2 flex gap-0.5 opacity-0 transition-opacity focus-within:opacity-100 group-hover/item:opacity-100">
                {showArchived ? (
                  <>
                    <RowAction
                      label={`${strings.restore}: ${conversation.title}`}
                      onClick={() => onRestore(conversation.id)}
                    >
                      <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    </RowAction>
                    <RowAction
                      label={`${strings.deleteForever}: ${conversation.title}`}
                      destructive
                      onClick={() => {
                        // Irreversible and it takes every message with it, so
                        // the confirmation names the thread rather than asking
                        // a generic "are you sure?".
                        const ok = window.confirm(
                          `Permanently delete “${conversation.title}” and all of its messages? This cannot be undone.`,
                        )
                        if (ok) onDelete(conversation.id)
                      }}
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </RowAction>
                  </>
                ) : (
                  <>
                    <RowAction
                      label={`${strings.rename}: ${conversation.title}`}
                      onClick={() => setEditingId(conversation.id)}
                    >
                      <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                    </RowAction>
                    <RowAction
                      label={`${strings.archive}: ${conversation.title}`}
                      onClick={() => onArchive(conversation.id)}
                    >
                      <Archive className="h-3.5 w-3.5" aria-hidden="true" />
                    </RowAction>
                  </>
                )}
              </span>
            </>
          )}
        </li>
      ))}
    </ul>
  )
}

function RowAction({
  label,
  onClick,
  destructive = false,
  children,
}: {
  label: string
  onClick: () => void
  destructive?: boolean
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      className={cn(
        'rounded p-1 text-ink-subtle transition-colors',
        destructive
          ? 'hover:bg-conflict-soft hover:text-conflict'
          : 'hover:bg-brand-100 hover:text-brand-800',
      )}
    >
      {children}
    </button>
  )
}

function RenameForm({
  conversation,
  strings,
  onDone,
  onRename,
}: {
  conversation: Conversation
  strings: Strings
  onDone: () => void
  onRename: (id: string, title: string) => void
}) {
  const [value, setValue] = useState(conversation.title)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    inputRef.current?.select()
  }, [])

  return (
    <form
      className="flex items-center gap-1 px-1 py-1"
      onSubmit={(event) => {
        event.preventDefault()
        const trimmed = value.trim()
        // An empty title violates a database CHECK; refusing here turns a
        // 422 into nothing happening.
        if (trimmed) onRename(conversation.id, trimmed)
        onDone()
      }}
    >
      <input
        ref={inputRef}
        value={value}
        onChange={(event) => setValue(event.target.value)}
        // Matches `ck_conversations_title_length`.
        maxLength={200}
        aria-label={`${strings.rename}: ${conversation.title}`}
        onKeyDown={(event) => {
          if (event.key === 'Escape') onDone()
        }}
        className="min-w-0 flex-1 rounded-md border border-brand-200 px-1.5 py-1 text-xs text-ink outline-none focus:border-brand-600"
      />
      <button
        type="submit"
        aria-label={strings.save}
        className="rounded p-1 text-brand-700 hover:bg-brand-50"
      >
        <Check className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      <button
        type="button"
        onClick={onDone}
        aria-label={strings.cancelEdit}
        className="rounded p-1 text-ink-subtle hover:bg-surface-sunken"
      >
        <X className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </form>
  )
}
