import { Archive, LogOut, PanelLeftClose, Plus, UserCircle2, Wrench } from 'lucide-react'
import { NavLink } from 'react-router-dom'

import { Logo } from '@/components/ui/Logo'
import { useAuthSession } from '@/features/auth/context'
import { LanguageSelector } from '@/features/language/LanguageSelector'
import { useCorpusStatus } from '@/features/chat/useCorpusStatus'
import type { Conversation } from '@/features/chat/types'
import type { LoadState } from '@/features/chat/useChat'
import { cn } from '@/lib/cn'
import type { Strings } from '@/lib/i18n'
import type { Language } from '@/lib/api/types'

import { ConversationList } from './ConversationList'

/**
 * Navigation and conversation history.
 *
 * Deep purple, because this is the one surface where the brand colour can be a
 * large field without fighting the answer content beside it. The logo is drawn
 * as SVG rather than loaded from the PNG precisely for this background — the
 * raster asset's bubble dots are alpha holes and would show purple through.
 *
 * "Recent" is account history now, not a browser cache: it comes from
 * `GET /api/v1/conversations`, scoped to the signed-in tenant by the server.
 * The old "stored in this browser only" caveat has gone because it stopped
 * being true, not because it stopped being prominent.
 */
export function Sidebar({
  conversations,
  activeId,
  language,
  strings,
  listState,
  listErrorMessage,
  showArchived,
  onToggleArchived,
  onReloadList,
  onSelect,
  onNew,
  onRename,
  onArchive,
  onArchiveAll,
  onRestore,
  onDelete,
  onAsk,
  onClose,
  onLanguageChange,
}: {
  conversations: Conversation[]
  activeId: string
  language: Language
  strings: Strings
  listState: LoadState
  listErrorMessage: string | null
  showArchived: boolean
  onToggleArchived: (value: boolean) => void
  onReloadList: () => void
  onSelect: (id: string) => void
  onNew: () => void
  onRename: (id: string, title: string) => void
  onArchive: (id: string) => void
  onArchiveAll: () => void
  onRestore: (id: string) => void
  onDelete: (id: string) => void
  onAsk: (question: string) => void
  onClose: () => void
  onLanguageChange: (language: Language) => void
}) {
  const session = useAuthSession()
  // Shares the welcome screen's request: the backend caches corpus status per
  // tenant, so mounting both does not cost two full verification passes.
  const { status: corpus } = useCorpusStatus()
  const topics = corpus?.suggestions ?? []

  return (
    <div className="flex h-full w-72 flex-col border-r border-hairline bg-white">
      {/* --- brand ---------------------------------------------------------- */}
      <div className="flex items-center justify-between px-4 py-4">
        <NavLink to="/" className="min-w-0" aria-label="AUra home">
          <Logo />
          <span className="mt-0.5 block text-[0.6875rem] text-ink-subtle">
            {strings.appTagline}
          </span>
        </NavLink>

        <button
          type="button"
          onClick={onClose}
          // Distinct from the header toggle's "Collapse sidebar": two controls
          // sharing an accessible name is ambiguous to a screen reader.
          aria-label="Close sidebar"
          className="rounded-lg p-1.5 text-ink-subtle transition-colors hover:bg-brand-50 hover:text-brand-800 lg:hidden"
        >
          <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      {/* --- new conversation ----------------------------------------------- */}
      <div className="px-3">
        <button
          type="button"
          onClick={onNew}
          className="flex w-full items-center gap-2 rounded-xl bg-brand-800 px-3 py-2.5 text-sm font-medium text-white transition-colors hover:bg-brand-700"
        >
          <Plus className="h-4 w-4" aria-hidden="true" />
          {strings.newConversation}
        </button>
      </div>

      <nav className="mt-5 flex-1 overflow-y-auto px-3 pb-2" aria-label="Sidebar">
        {/* --- recent ------------------------------------------------------- */}
        <div className="mb-1.5 flex items-baseline justify-between gap-2 px-2">
          <h2 className="text-[0.6875rem] font-semibold uppercase tracking-wide text-ink-subtle">
            {showArchived ? strings.showArchived : strings.recentConversations}
          </h2>
          <button
            type="button"
            onClick={() => onToggleArchived(!showArchived)}
            className="rounded text-[0.6875rem] font-medium text-brand-700 underline-offset-2 hover:underline"
          >
            {showArchived ? strings.hideArchived : strings.showArchived}
          </button>
        </div>

        <ConversationList
          conversations={conversations}
          activeId={activeId}
          state={listState}
          errorMessage={listErrorMessage}
          showArchived={showArchived}
          strings={strings}
          onSelect={onSelect}
          onRename={onRename}
          onArchive={onArchive}
          onRestore={onRestore}
          onDelete={onDelete}
          onRetry={onReloadList}
        />

        {/* Archives every thread at once, for starting a demo from a clean
            screen. It is the archive action, not a delete: the threads stay
            readable under "Show archived" and can be restored. Only offered
            in the active view, and only when there is something to archive. */}
        {!showArchived && conversations.length > 0 && (
          <button
            type="button"
            onClick={onArchiveAll}
            className="mt-1.5 flex w-full items-center gap-1.5 rounded px-2 py-1 text-[0.6875rem] font-medium text-ink-subtle underline-offset-2 transition-colors hover:text-brand-700 hover:underline"
          >
            <Archive className="h-3 w-3" aria-hidden="true" />
            {strings.archiveAll}
          </button>
        )}

        <p className="mt-1.5 px-2 text-[0.6875rem] leading-4 text-ink-subtle">
          Saved to your AUra account. Archived conversations are kept until you
          delete them.
        </p>

        {/* --- topics -------------------------------------------------------
            Derived from indexed headings and verified against retrieval by the
            backend, like the welcome-screen chips. The whole section is hidden
            when nothing survived verification: an empty "Suggested topics"
            heading reads as a loading bug, and a hard-coded list here would
            reintroduce the dead links this replaced. */}
        {topics.length > 0 && (
          <>
            <SectionHeading className="mt-6">{strings.suggestedTopics}</SectionHeading>
            <ul className="space-y-0.5">
              {topics.map((topic) => (
                <li key={topic.text}>
                  <button
                    type="button"
                    onClick={() => onAsk(topic.text)}
                    title={topic.sourceTitle ?? undefined}
                    className="w-full truncate rounded-lg px-2 py-1.5 text-left text-xs text-ink-muted transition-colors hover:bg-surface-sunken hover:text-brand-800"
                  >
                    {topic.label}
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}

        {/* --- tools -------------------------------------------------------- */}
        <SectionHeading className="mt-6">{strings.workflows}</SectionHeading>
        <NavLink
          to="/tools"
          className={({ isActive }) =>
            cn(
              'flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs transition-colors',
              isActive
                ? 'bg-brand-50 font-medium text-brand-800'
                : 'text-ink-muted hover:bg-surface-sunken hover:text-brand-800',
            )
          }
        >
          <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
          Calculators and workflows
        </NavLink>
      </nav>

      {/* --- settings / profile --------------------------------------------- */}
      <div className="space-y-3 border-t border-hairline p-3">
        <LanguageSelector
          value={language}
          onChange={onLanguageChange}
          label={strings.language}
        />

        {/* The profile slot reports the session that actually exists. In
            development that is the proxy identity, and it says so rather than
            showing a person who is not signed in. */}
        <div className="flex items-center gap-2 rounded-lg bg-surface-sunken px-2.5 py-2">
          <UserCircle2 className="h-5 w-5 shrink-0 text-ink-subtle" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs font-medium text-ink">
              {session.isSignedIn ? session.label : strings.signedOut}
            </p>
            <p className="truncate text-[0.6875rem] text-ink-subtle">
              {session.isSignedIn ? session.detail : strings.signedOut}
            </p>
          </div>

          {session.canSignOut && (
            <button
              type="button"
              onClick={session.signOut}
              aria-label={strings.signOut}
              className="rounded p-1 text-ink-subtle transition-colors hover:bg-brand-100 hover:text-brand-800"
            >
              <LogOut className="h-4 w-4" aria-hidden="true" />
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

function SectionHeading({
  children,
  className,
}: {
  children: React.ReactNode
  className?: string
}) {
  return (
    <h2
      className={cn(
        'mb-1.5 px-2 text-[0.6875rem] font-semibold uppercase tracking-wide text-ink-subtle',
        className,
      )}
    >
      {children}
    </h2>
  )
}
