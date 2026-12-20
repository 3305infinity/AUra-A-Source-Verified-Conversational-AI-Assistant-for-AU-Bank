/**
 * Conversation state, backed by the server.
 *
 * ## What changed, and why it matters
 *
 * This used to keep conversations in `localStorage`, because there was no
 * conversations endpoint to sync with. There is one now, so history belongs to
 * the *account* rather than to the browser: signing in elsewhere shows the
 * same threads, and clearing site data no longer destroys them. The sidebar's
 * "stored in this browser only" caveat is gone because it is no longer true.
 *
 * ## The draft thread
 *
 * A new conversation is local until its first question. Creating a row the
 * moment someone clicks "New conversation" would fill an account's history
 * with empty threads nobody asked for, so `POST /conversations` is deferred to
 * the first send and the two calls are made back to back.
 *
 * ## Idempotency
 *
 * Every submission carries a `client_message_id`, and Retry resends the same
 * one. The case that matters is a request that reached the server and whose
 * response was lost: without the key, retrying asks the workflow the same
 * question again and stores a second answer; with it, the server hands back
 * the turn it already has. `submitCalculation` is the deliberate exception —
 * different inputs are a genuinely different question and get a fresh key.
 *
 * ## Why a completed calculation appends instead of replacing
 *
 * When an EMI question comes back as `needs_input`, that exchange is already
 * stored. Supplying the figures is therefore a second submission, and it is
 * shown as one. Rewriting the earlier turn in place — which is what this did
 * while state was local — would make the live transcript disagree with the
 * one the server returns on reload, and the stored version is the real one.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { AuraApiError } from '@/lib/api/errors'
import {
  createConversation,
  deleteConversation as deleteConversationRequest,
  getConversation,
  listConversations,
  postConversationMessage,
  updateConversation,
} from '@/lib/api/conversations'
import { newId } from '@/lib/id'
import type { CalculationInputsWrite } from '@/lib/api/assistantTypes'
import type { ConversationMessage, ConversationSummary } from '@/lib/api/conversationTypes'
import type { Language } from '@/lib/api/types'

import type { AssistantMessage, ChatMessage, Conversation } from './types'

/** The not-yet-created thread. Never sent to the server. */
export const DRAFT_ID = 'draft'

const PAGE_SIZE = 50
/** The server caps a message page at 200; one page covers any real thread. */
const MESSAGE_PAGE_SIZE = 200

export type LoadState = 'idle' | 'loading' | 'ready' | 'error'

export interface UseChatResult {
  /** Threads in the current view (active, or archived when toggled). */
  conversations: Conversation[]
  activeConversation: Conversation
  activeId: string
  isSending: boolean

  listState: LoadState
  listError: AuraApiError | null
  threadState: LoadState
  threadError: AuraApiError | null
  showArchived: boolean

  setShowArchived: (value: boolean) => void
  reloadList: () => void
  reloadThread: () => void

  selectConversation: (id: string) => void
  startConversation: () => void
  renameConversation: (id: string, title: string) => Promise<void>
  archiveConversation: (id: string) => Promise<void>
  /** Archives every active thread, one call each. Never deletes. */
  archiveAllConversations: () => Promise<void>
  restoreConversation: (id: string) => Promise<void>
  /** Permanent, and it takes every message with it. */
  deleteConversation: (id: string) => Promise<void>

  /** `languageOverride` applies to this turn only; it does not change the interface. */
  send: (question: string, languageOverride?: Language) => void
  retry: (messageId: string) => void
  submitCalculation: (messageId: string, calculation: CalculationInputsWrite) => void
  cancel: () => void
}

function draftConversation(): Conversation {
  const now = Date.now()
  return {
    id: DRAFT_ID,
    title: 'New conversation',
    createdAt: now,
    updatedAt: now,
    archivedAt: null,
    messages: [],
    messageCount: 0,
  }
}

function toConversation(summary: ConversationSummary, messages: ChatMessage[]): Conversation {
  return {
    id: summary.id,
    title: summary.title,
    createdAt: Date.parse(summary.created_at),
    updatedAt: Date.parse(summary.updated_at),
    archivedAt: summary.archived_at ? Date.parse(summary.archived_at) : null,
    messages,
    messageCount: summary.message_count,
  }
}

/**
 * Turn a stored transcript into chat messages.
 *
 * An assistant turn read back from the server has no `question` of its own —
 * the server stores the question as its own row. It is recovered from the
 * preceding user turn so that a reopened `needs_input` prompt can still be
 * completed, rather than being a dead end after a reload.
 */
function toChatMessages(stored: ConversationMessage[], language: Language): ChatMessage[] {
  let lastQuestion = ''
  return stored.map((message): ChatMessage => {
    if (message.role === 'user') {
      lastQuestion = message.content
      return {
        id: message.id,
        role: 'user',
        text: message.content,
        at: Date.parse(message.created_at),
      }
    }
    return {
      id: message.id,
      role: 'assistant',
      at: Date.parse(message.created_at),
      status: 'complete',
      response: message.response,
      text: message.content,
      error: null,
      // The language of the request was not stored; the viewer's current
      // choice is the honest stand-in, and it only drives the
      // "answered in another language" notice.
      requestedLanguage: language,
      question: lastQuestion,
      calculation: null,
      clientMessageId: null,
      evidenceStatus: message.evidence_status,
      withheldClaims: message.withheld_claims,
    }
  })
}

function asApiError(error: unknown): AuraApiError {
  return error instanceof AuraApiError
    ? error
    : new AuraApiError('server', 'Something went wrong while talking to AUra.')
}

export function useChat(language: Language): UseChatResult {
  const [summaries, setSummaries] = useState<ConversationSummary[]>([])
  const [listState, setListState] = useState<LoadState>('loading')
  const [listError, setListError] = useState<AuraApiError | null>(null)
  const [showArchived, setShowArchived] = useState(false)
  const [listToken, setListToken] = useState(0)

  const [draft, setDraft] = useState<Conversation>(draftConversation)
  const [activeId, setActiveId] = useState<string>(DRAFT_ID)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [threadState, setThreadState] = useState<LoadState>('idle')
  const [threadError, setThreadError] = useState<AuraApiError | null>(null)
  const [threadToken, setThreadToken] = useState(0)

  const [isSending, setIsSending] = useState(false)

  const abortRef = useRef<AbortController | null>(null)
  const mountedRef = useRef(true)
  /**
   * The current list, readable without making it a dependency.
   *
   * `archiveAllConversations` walks the threads one at a time and each call
   * updates the list it is walking. Closing over the state value would make
   * the callback change on every write, and reading a stale copy would archive
   * rows that are already gone.
   */
  const summariesRef = useRef<ConversationSummary[]>([])
  summariesRef.current = summaries
  /**
   * Which thread's messages are currently in `messages`.
   *
   * Without this, the first question in a draft destroyed itself: creating
   * the thread changes `activeId`, the effect below saw a new id and
   * refetched, and the refetch replaced the optimistic turn — including a
   * failed one, whose error message vanished before it could be read — with
   * whatever the server had at that instant.
   */
  const loadedIdRef = useRef<string>(DRAFT_ID)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      abortRef.current?.abort()
    }
  }, [])

  /* ---------------------------------------------------------------- list */

  useEffect(() => {
    let cancelled = false
    setListState('loading')
    setListError(null)

    listConversations({ limit: PAGE_SIZE, include_archived: showArchived })
      .then((page) => {
        if (cancelled) return
        setSummaries(page.items)
        setListState('ready')
      })
      .catch((error: unknown) => {
        if (cancelled) return
        setListError(asApiError(error))
        setListState('error')
      })

    return () => {
      cancelled = true
    }
  }, [showArchived, listToken])

  const reloadList = useCallback(() => setListToken((token) => token + 1), [])

  /* -------------------------------------------------------------- thread */

  useEffect(() => {
    if (activeId === DRAFT_ID) {
      loadedIdRef.current = DRAFT_ID
      setThreadState('idle')
      setThreadError(null)
      return
    }

    // Already here: either just created by a send, or already fetched.
    if (loadedIdRef.current === activeId) return

    let cancelled = false
    setThreadState('loading')
    setThreadError(null)

    getConversation(activeId, { limit: MESSAGE_PAGE_SIZE })
      .then((detail) => {
        if (cancelled) return
        setMessages(toChatMessages(detail.messages, language))
        loadedIdRef.current = activeId
        setThreadState('ready')
      })
      .catch((error: unknown) => {
        if (cancelled) return
        setThreadError(asApiError(error))
        setThreadState('error')
      })

    return () => {
      cancelled = true
    }
    // `language` is deliberately not a dependency: it only supplies a fallback
    // for turns already on screen, and refetching the thread every time the
    // selector changes would discard an in-flight answer.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId, threadToken])

  const reloadThread = useCallback(() => {
    loadedIdRef.current = ''
    setThreadToken((token) => token + 1)
  }, [])

  /* ------------------------------------------------------------ assembly */

  const conversations = useMemo(
    () => summaries.map((summary) => toConversation(summary, [])),
    [summaries],
  )

  const activeSummary = summaries.find((summary) => summary.id === activeId)
  const activeConversation = useMemo<Conversation>(() => {
    if (activeId === DRAFT_ID) return { ...draft, messages }
    if (activeSummary) return toConversation(activeSummary, messages)
    // Selected but not in the current page — e.g. an archived thread opened
    // while the list shows active ones. The messages are still real.
    return { ...draftConversation(), id: activeId, messages }
  }, [activeId, activeSummary, draft, messages])

  const patchMessage = useCallback(
    (messageId: string, update: (message: AssistantMessage) => AssistantMessage) => {
      setMessages((current) =>
        current.map((message) =>
          message.id === messageId && message.role === 'assistant' ? update(message) : message,
        ),
      )
    },
    [],
  )

  const upsertSummary = useCallback(
    (summary: ConversationSummary) => {
      setSummaries((current) => {
        const without = current.filter((item) => item.id !== summary.id)
        // The two listings are exclusive: `include_archived=true` returns
        // archived threads *instead of* live ones. Splicing a live thread
        // into the archived view would show a row the server would not.
        const belongsHere = (summary.archived_at !== null) === showArchived
        return belongsHere ? [summary, ...without] : without
      })
    },
    [showArchived],
  )

  /* ---------------------------------------------------------------- send */

  /**
   * Issue one submission and resolve its placeholder.
   *
   * Returns nothing; everything it reports goes through state. The thread id
   * is a parameter rather than read from state so that the very first
   * question — which creates the thread and sends into it in one go — cannot
   * race the state update that selects it.
   */
  const run = useCallback(
    async (
      conversationId: string,
      placeholderId: string,
      userPlaceholderId: string,
      question: string,
      lang: Language,
      calculation: CalculationInputsWrite | null,
      clientMessageId: string,
    ) => {
      abortRef.current?.abort()
      const controller = new AbortController()
      abortRef.current = controller
      setIsSending(true)

      try {
        const turn = await postConversationMessage(
          conversationId,
          {
            question,
            language: lang,
            calculation,
            client_message_id: clientMessageId,
            // Stored with the answer, so a reopened thread can still explain
            // why its evidence was or was not sufficient.
            include_assessment: true,
          },
          { signal: controller.signal },
        )
        if (!mountedRef.current) return

        // Swap the optimistic ids for the stored ones. Without this a later
        // reload would renumber every turn and React would rebuild the list.
        setMessages((current) =>
          current.map((message) => {
            if (message.id === userPlaceholderId && message.role === 'user') {
              return {
                ...message,
                id: turn.user_message.id,
                // Adopt the server's stored text, not the text that was typed.
                // When a message contains a credential the server strips it
                // before storing — "my OTP is [redacted]" — and until this
                // line the optimistic bubble kept the raw OTP on screen for
                // the rest of the session, contradicting the notice sitting
                // directly beneath it. A reload already showed the redacted
                // form, so the two views disagreed as well.
                text: turn.user_message.content,
              }
            }
            if (message.id === placeholderId && message.role === 'assistant') {
              return {
                ...message,
                id: turn.assistant_message.id,
                status: 'complete',
                response: turn.assistant_message.response,
                text: turn.assistant_message.content,
                error: null,
                clientMessageId: null,
                // The POST response has been through the same evidence
                // re-check a reload runs, so a turn whose source lost
                // approval mid-flight is drawn as withdrawn immediately
                // rather than only after the next reload.
                evidenceStatus: turn.assistant_message.evidence_status,
                withheldClaims: turn.assistant_message.withheld_claims,
              }
            }
            return message
          }),
        )
        upsertSummary(turn.conversation)
      } catch (error) {
        if (!mountedRef.current) return
        const apiError = asApiError(error)
        patchMessage(placeholderId, (message) => ({
          ...message,
          // A cancellation is the user's own doing, not a failure to report.
          status: apiError.kind === 'cancelled' ? 'cancelled' : 'error',
          error: apiError.kind === 'cancelled' ? null : apiError,
        }))
      } finally {
        if (mountedRef.current && abortRef.current === controller) {
          setIsSending(false)
          abortRef.current = null
        }
      }
    },
    [patchMessage, upsertSummary],
  )

  /** Append the optimistic pair and return the ids they were given. */
  const appendTurn = useCallback(
    (question: string, lang: Language, calculation: CalculationInputsWrite | null) => {
      const at = Date.now()
      const userId = newId()
      const assistantId = newId()
      const clientMessageId = newId()

      const user: ChatMessage = { id: userId, role: 'user', text: question, at }
      const placeholder: AssistantMessage = {
        id: assistantId,
        role: 'assistant',
        at,
        status: 'pending',
        response: null,
        text: '',
        error: null,
        requestedLanguage: lang,
        question,
        calculation,
        clientMessageId,
        evidenceStatus: 'not_applicable',
        withheldClaims: 0,
      }
      setMessages((current) => [...current, user, placeholder])
      return { userId, assistantId, clientMessageId }
    },
    [],
  )

  const submit = useCallback(
    (
      question: string,
      calculation: CalculationInputsWrite | null,
      // An explicit language for this one turn. The example conversations on
      // the welcome screen need it: they switch the interface *and* send in
      // the same click, and React has not applied the new `language` prop by
      // the time this runs, so without it the first Hindi example would be
      // asked in English.
      languageOverride?: Language,
    ) => {
      const trimmed = question.trim()
      if (!trimmed) return

      const lang = languageOverride ?? language
      const ids = appendTurn(trimmed, lang, calculation)

      if (activeId !== DRAFT_ID) {
        void run(
          activeId,
          ids.assistantId,
          ids.userId,
          trimmed,
          lang,
          calculation,
          ids.clientMessageId,
        )
        return
      }

      // First question in a draft: create the thread, then send into it.
      void createConversation()
        .then((created) => {
          if (!mountedRef.current) return
          upsertSummary(created)
          // Claim the thread before selecting it, so the effect above does
          // not treat this as a navigation and refetch over the turn that is
          // about to be sent.
          loadedIdRef.current = created.id
          setActiveId(created.id)
          setDraft(draftConversation())
          return run(
            created.id,
            ids.assistantId,
            ids.userId,
            trimmed,
            lang,
            calculation,
            ids.clientMessageId,
          )
        })
        .catch((error: unknown) => {
          if (!mountedRef.current) return
          const apiError = asApiError(error)
          patchMessage(ids.assistantId, (message) => ({
            ...message,
            status: 'error',
            error: apiError,
          }))
        })
    },
    [activeId, appendTurn, language, patchMessage, run, upsertSummary],
  )

  const send = useCallback(
    (question: string, languageOverride?: Language) =>
      submit(question, null, languageOverride),
    [submit],
  )

  const retry = useCallback(
    (messageId: string) => {
      const target = messages.find(
        (message): message is AssistantMessage =>
          message.role === 'assistant' && message.id === messageId,
      )
      if (!target) return

      // A failed first question left the draft uncreated; start over cleanly
      // rather than resending into a thread that does not exist. Both halves
      // of the turn go — dropping only the failed reply would leave the
      // question orphaned above the one `submit` is about to append.
      if (activeId === DRAFT_ID) {
        const index = messages.indexOf(target)
        const userTurnId = messages[index - 1]?.id
        setMessages((current) =>
          current.filter((message) => message.id !== messageId && message.id !== userTurnId),
        )
        submit(target.question, target.calculation)
        return
      }

      const userTurn = messages[messages.indexOf(target) - 1]
      patchMessage(messageId, (message) => ({
        ...message,
        status: 'pending',
        error: null,
        response: null,
        // Cleared with the response it described. Leaving a stale `withheld`
        // here would draw the in-flight retry as a withdrawn answer.
        evidenceStatus: 'not_applicable',
        withheldClaims: 0,
      }))
      void run(
        activeId,
        messageId,
        userTurn?.id ?? '',
        target.question,
        target.requestedLanguage,
        target.calculation,
        // The same key on purpose. See the module note.
        target.clientMessageId ?? newId(),
      )
    },
    [activeId, messages, patchMessage, run, submit],
  )

  /**
   * Answer a `needs_input` prompt by asking again with the figures supplied.
   *
   * A new turn, not an edit of the old one — the earlier exchange is already
   * stored, and pretending otherwise would make this transcript disagree with
   * the one a reload returns.
   */
  const submitCalculation = useCallback(
    (messageId: string, calculation: CalculationInputsWrite) => {
      const target = messages.find(
        (message): message is AssistantMessage =>
          message.role === 'assistant' && message.id === messageId,
      )
      if (!target) return
      submit(target.question, calculation)
    },
    [messages, submit],
  )

  const cancel = useCallback(() => abortRef.current?.abort(), [])

  /* --------------------------------------------------------- navigation */

  const selectConversation = useCallback((id: string) => {
    abortRef.current?.abort()
    setMessages([])
    loadedIdRef.current = ''
    setActiveId(id)
  }, [])

  const startConversation = useCallback(() => {
    abortRef.current?.abort()
    setDraft(draftConversation())
    setMessages([])
    setActiveId(DRAFT_ID)
  }, [])

  /* ------------------------------------------------------------ lifecycle */

  const renameConversation = useCallback(
    async (id: string, title: string) => {
      const trimmed = title.trim()
      if (!trimmed) return
      const updated = await updateConversation(id, { title: trimmed })
      if (!mountedRef.current) return
      upsertSummary(updated)
    },
    [upsertSummary],
  )

  const setArchived = useCallback(
    async (id: string, archived: boolean) => {
      const updated = await updateConversation(id, { archived })
      if (!mountedRef.current) return
      // Archiving removes it from the active list, and restoring removes it
      // from the archived one — either way the current view no longer holds
      // it, so drop it rather than showing a row the server would not return.
      setSummaries((current) => current.filter((summary) => summary.id !== updated.id))
      if (activeId === id) startConversation()
    },
    [activeId, startConversation],
  )

  const archiveConversation = useCallback(
    (id: string) => setArchived(id, true),
    [setArchived],
  )

  const archiveAllConversations = useCallback(async () => {
    // The API has no bulk endpoint, deliberately: there is no request in this
    // system that can affect every row of a collection at once. So this is
    // what it says it is -- the same per-conversation call, repeated, one at a
    // time rather than in parallel so a failure stops instead of firing a
    // burst of writes nobody asked to retry.
    //
    // It archives. It never deletes: an archived thread is still readable and
    // restorable, and clearing a demo screen must not be a way to destroy a
    // record of what the bank told someone.
    const targets = summariesRef.current.filter((summary) => !summary.archived_at)
    for (const summary of targets) {
      const updated = await updateConversation(summary.id, { archived: true })
      if (!mountedRef.current) return
      setSummaries((current) => current.filter((item) => item.id !== updated.id))
    }
    if (targets.length > 0 && mountedRef.current) startConversation()
  }, [startConversation])
  const restoreConversation = useCallback(
    (id: string) => setArchived(id, false),
    [setArchived],
  )

  const deleteConversation = useCallback(
    async (id: string) => {
      await deleteConversationRequest(id)
      if (!mountedRef.current) return
      setSummaries((current) => current.filter((summary) => summary.id !== id))
      if (activeId === id) startConversation()
    },
    [activeId, startConversation],
  )

  return {
    conversations,
    activeConversation,
    activeId,
    isSending,
    listState,
    listError,
    threadState,
    threadError,
    showArchived,
    setShowArchived,
    reloadList,
    reloadThread,
    selectConversation,
    startConversation,
    renameConversation,
    archiveConversation,
    archiveAllConversations,
    restoreConversation,
    deleteConversation,
    send,
    retry,
    submitCalculation,
    cancel,
  }
}
