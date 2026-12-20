import { useCallback, useEffect, useState } from 'react'
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { PanelLeft } from 'lucide-react'

import { Button } from '@/components/ui/Button'
import { Logo } from '@/components/ui/Logo'
import { Spinner } from '@/components/ui/Spinner'
import { ChatView } from '@/features/chat/ChatView'
import { useChat } from '@/features/chat/useChat'
import { Sidebar } from '@/features/sidebar/Sidebar'
import { AdminDashboard } from '@/features/admin/AdminDashboard'
import { EmbedDemo } from '@/features/embed/EmbedDemo'
import { listWidgets } from '@/lib/api/widgets'
import { WorkflowsPanel } from '@/features/workflows/WorkflowsPanel'
import { cn } from '@/lib/cn'
import { stringsFor } from '@/lib/i18n'
import type { Language } from '@/lib/api/types'
import { useLanguage } from '@/lib/useLanguage'

/** Below this the sidebar becomes an overlay rather than a column. */
const DESKTOP_BREAKPOINT = 1024

/**
 * Loads the real embed id before rendering the demo host page.
 *
 * A failure is not fatal here: the page still renders and the snippet falls
 * back to a named placeholder, which is honest about there being no widget
 * registered rather than printing an id that would not work.
 */
function EmbedDemoRoute() {
  const [widgetId, setWidgetId] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    listWidgets()
      .then((widgets) => {
        if (!cancelled) setWidgetId(widgets[0]?.publicId ?? null)
      })
      .catch(() => {
        if (!cancelled) setWidgetId(null)
      })
    return () => {
      cancelled = true
    }
  }, [])

  return <EmbedDemo widgetId={widgetId} />
}

/**
 * Application shell.
 *
 * Responsive behaviour: at >=1024px the sidebar is a persistent column that
 * can be collapsed; below that it is an overlay with a scrim, closed by
 * default so the conversation gets the whole viewport on a phone. Selecting
 * anything in it closes it on mobile — a nav that stays open over the content
 * it just navigated to is a common and annoying bug.
 */
export default function App() {
  const [language, setLanguage] = useLanguage()
  const strings = stringsFor(language)
  const chat = useChat(language)
  /**
   * Send a question, optionally in a language other than the current one.
   *
   * The welcome screen's example conversations are the only caller that
   * passes a language. They need both halves of this and in this order: the
   * turn itself must carry the language, because `useChat` closed over the
   * old one and React has not re-rendered yet, and the interface must follow,
   * because a Hindi answer under English chrome reads as a bug rather than a
   * demonstration.
   */
  const askIn = useCallback(
    (question: string, next?: Language) => {
      if (next && next !== language) setLanguage(next)
      chat.send(question, next)
    },
    [chat, language, setLanguage],
  )

  const navigate = useNavigate()
  const location = useLocation()

  const [isDesktop, setIsDesktop] = useState(
    () => typeof window !== 'undefined' && window.innerWidth >= DESKTOP_BREAKPOINT,
  )
  const [sidebarOpen, setSidebarOpen] = useState(isDesktop)

  useEffect(() => {
    const query = window.matchMedia(`(min-width: ${DESKTOP_BREAKPOINT}px)`)
    const sync = (event: MediaQueryListEvent | MediaQueryList) => {
      setIsDesktop(event.matches)
      setSidebarOpen(event.matches)
    }
    sync(query)
    query.addEventListener('change', sync)
    return () => query.removeEventListener('change', sync)
  }, [])

  /** Close the overlay after any navigation on a small screen. */
  const closeOnMobile = useCallback(() => {
    if (!isDesktop) setSidebarOpen(false)
  }, [isDesktop])

  /** Ask from anywhere: route to the chat, then send. */
  const ask = useCallback(
    (question: string) => {
      navigate('/')
      chat.send(question)
      closeOnMobile()
    },
    [chat, closeOnMobile, navigate],
  )

  // The embed demo stands in for a customer's website, so it renders without
  // AUra's own chrome. Framing a "host page" inside this app's sidebar would
  // show the widget next to the product it is meant to be embedded away from.
  // Placed after every hook above, so the hook order never varies.
  if (location.pathname === '/embed-demo') {
    return (
      <div className="h-dvh overflow-y-auto bg-surface-sunken">
        <EmbedDemoRoute />
      </div>
    )
  }

  return (
    <div className="flex h-dvh overflow-hidden bg-surface-sunken">
      {/* --- sidebar ------------------------------------------------------ */}
      <aside
        className={cn(
          'z-30 h-full shrink-0 transition-transform duration-200',
          isDesktop
            ? sidebarOpen
              ? 'relative translate-x-0'
              : 'relative -ml-72 -translate-x-full'
            : cn(
                'fixed inset-y-0 left-0',
                sidebarOpen ? 'translate-x-0' : '-translate-x-full',
              ),
        )}
        aria-hidden={!sidebarOpen}
      >
        <Sidebar
          conversations={chat.conversations}
          activeId={chat.activeId}
          language={language}
          strings={strings}
          listState={chat.listState}
          listErrorMessage={chat.listError?.message ?? null}
          showArchived={chat.showArchived}
          onToggleArchived={chat.setShowArchived}
          onReloadList={chat.reloadList}
          onSelect={(id) => {
            chat.selectConversation(id)
            navigate('/')
            closeOnMobile()
          }}
          onNew={() => {
            chat.startConversation()
            navigate('/')
            closeOnMobile()
          }}
          // These return promises; a rejection is already surfaced by the
          // list reload that follows, so there is nothing further to await.
          onRename={(id, title) => void chat.renameConversation(id, title)}
          onArchive={(id) => void chat.archiveConversation(id)}
          onArchiveAll={() => void chat.archiveAllConversations()}
          onRestore={(id) => void chat.restoreConversation(id)}
          onDelete={(id) => void chat.deleteConversation(id)}
          onAsk={ask}
          onClose={() => setSidebarOpen(false)}
          onLanguageChange={setLanguage}
        />
      </aside>

      {/* Scrim. Mobile only — on desktop the sidebar does not overlay. */}
      {sidebarOpen && !isDesktop && (
        <button
          type="button"
          aria-label="Close navigation"
          onClick={() => setSidebarOpen(false)}
          className="fixed inset-0 z-20 bg-ink/30 backdrop-blur-[1px]"
        />
      )}

      {/* --- main --------------------------------------------------------- */}
      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-hairline bg-white px-3 py-2.5">
          <button
            type="button"
            onClick={() => setSidebarOpen((open) => !open)}
            aria-label={sidebarOpen ? strings.collapseSidebar : strings.expandSidebar}
            aria-expanded={sidebarOpen}
            className="rounded-lg p-1.5 text-ink-muted transition-colors hover:bg-brand-50 hover:text-brand-800"
          >
            <PanelLeft className="h-4.5 w-4.5" aria-hidden="true" />
          </button>

          {/* The lockup appears in the header only when the sidebar is hidden,
              so the brand is never shown twice at once. */}
          {!sidebarOpen && <Logo className="scale-90" />}
        </header>

        <div className="min-h-0 flex-1">
          <Routes>
            <Route
              path="/"
              element={
                chat.threadState === 'loading' ? (
                  <div
                    className="flex h-full items-center justify-center gap-2 text-sm text-ink-muted"
                    role="status"
                    aria-live="polite"
                  >
                    <Spinner className="h-4 w-4" />
                    {strings.openingConversation}
                  </div>
                ) : chat.threadState === 'error' ? (
                  <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
                    <p className="text-sm text-conflict" role="alert">
                      {strings.conversationFailed}
                    </p>
                    {chat.threadError && (
                      <p className="max-w-sm text-xs text-ink-subtle">
                        {chat.threadError.message}
                      </p>
                    )}
                    <Button onClick={chat.reloadThread}>{strings.retry}</Button>
                  </div>
                ) : (
                  <ChatView
                    conversation={chat.activeConversation}
                    isSending={chat.isSending}
                    strings={strings}
                    notice={
                      chat.activeConversation.archivedAt !== null
                        ? strings.archivedNotice
                        : null
                    }
                    onSend={askIn}
                    onCancel={chat.cancel}
                    onRetry={chat.retry}
                    onSubmitCalculation={chat.submitCalculation}
                    language={language}
                    onLanguageChange={setLanguage}
                  />
                )
              }
            />
            <Route
              path="/tools"
              element={
                <div className="h-full overflow-y-auto">
                  <WorkflowsPanel onAsk={ask} />
                </div>
              }
            />
            {/* The crawl control plane. Reachable by URL only: it is an
                operator surface, and the API refuses every call on it unless
                the caller's subject is in the server's `admin_subjects`. The
                route existing does not grant anything. */}
            <Route
              path="/admin/crawl"
              element={
                <div className="h-full overflow-y-auto">
                  <AdminDashboard />
                </div>
              }
            />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </div>
      </main>
    </div>
  )
}
