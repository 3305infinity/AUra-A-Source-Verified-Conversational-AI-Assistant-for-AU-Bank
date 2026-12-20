import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { AuthProvider } from './features/auth/AuthProvider'
import { configureApiClient } from './lib/api/client'
import { makeStoredTurn, makeSummary, mockConversationApi } from './test/conversationApi'
import {
  makeAnswer,
  makeAssistantResponse,
  makeCitation,
  makeClaim,
  makeEmiResponse,
  makeHandoffResponse,
  makeNeedsInputResponse,
} from './test/factories'

/**
 * Asking a question is three requests now, not one: list the account's
 * threads, create one, then post into it. `mockConversationApi` answers all
 * three the way the server does and keeps what it stored, so a test can
 * reopen a thread and see what is actually there — which is the only way to
 * prove persistence rather than assert that a mock returned its argument.
 *
 * The app is wrapped in `AuthProvider`. With no `VITE_CLERK_PUBLISHABLE_KEY`
 * in the test environment it resolves to the development mode: no token is
 * attached, and the app renders.
 */
function renderApp() {
  return render(
    <MemoryRouter>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  )
}

/** The list request fires on mount; nothing is stable until it lands. */
async function waitForReady() {
  await waitFor(() =>
    expect(screen.queryByText('Loading your conversations…')).not.toBeInTheDocument(),
  )
}

/** Every `POST …/messages` the app made, in order. */
function submissions(api: ReturnType<typeof mockConversationApi>) {
  return api.calls.filter((call) => call.method === 'POST' && call.path.includes('/messages'))
}

/** jsdom reports 1024px wide, which is desktop. Force the mobile branch. */
function setViewport(matches: boolean) {
  window.matchMedia = ((query: string) => ({
    matches,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia
}

describe('App', () => {
  beforeEach(() => {
    // The language selector persists its choice, and a test that switches to
    // Hindi would otherwise leave every later test looking for English
    // strings in a Hindi interface.
    window.localStorage.clear()
    configureApiClient({
      baseUrl: '/api',
      timeoutMs: 5000,
      getToken: () => null,
      onUnauthenticated: null,
    })
    setViewport(true)
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  describe('welcome screen', () => {
    it('states the product constraints before the first question', async () => {
      mockConversationApi()
      renderApp()
      await waitForReady()

      expect(screen.getByText('What would you like to know?')).toBeInTheDocument()
      expect(screen.getByText('Every claim cited')).toBeInTheDocument()
      expect(screen.getByText('No access to your account')).toBeInTheDocument()
    })

    it('names the indexed documents without quoting text out of them', async () => {
      // The label is a fragment lifted from a retrieved chunk. Against the
      // live corpus these read "Parameters particulars", "Account" and "5
      // free transactions in a month" -- rows of a fee table, listed under a
      // heading that promised documents. The document is what gets named now.
      mockConversationApi({
        corpus: {
          suggestions: [
            {
              text: 'Tell me about Annual Fees.',
              label: '5 free transactions in a month',
              source_title: 'Savings accounts — schedule of charges',
              source_url: 'https://bank.example.com/charges.pdf',
            },
          ],
        },
      })
      renderApp()
      await waitForReady()

      const main = within(screen.getByRole('main'))
      await waitFor(() =>
        expect(
          main.getByText('Savings accounts — schedule of charges'),
        ).toBeInTheDocument(),
      )
      expect(main.queryByText('5 free transactions in a month')).not.toBeInTheDocument()
      expect(main.getByRole('link', { name: /View source/ })).toHaveAttribute(
        'href',
        'https://bank.example.com/charges.pdf',
      )
    })

    it('does not show a source it has no title for', async () => {
      // Rather than falling back to the chunk fragment, which is how a table
      // row ends up presented as the name of a document.
      mockConversationApi({
        corpus: {
          suggestions: [
            { text: 'Tell me about Annual Fees.', label: 'Parameters particulars', source_title: null },
          ],
        },
      })
      renderApp()
      await waitForReady()

      const main = within(screen.getByRole('main'))
      await waitFor(() => expect(main.getByText('Sources')).toBeInTheDocument())
      expect(main.queryByText('Parameters particulars')).not.toBeInTheDocument()
    })

    it('names the document a starter question came from', async () => {
      mockConversationApi()
      renderApp()
      await waitForReady()

      await waitFor(() =>
        expect(screen.getAllByText('Schedule of Charges').length).toBeGreaterThan(0),
      )
    })

    it('says the knowledge base is awaiting content instead of inventing chips', async () => {
      // The honest state before approved documents are imported. The old
      // build showed six hand-written questions here, five of which the
      // corpus could not answer.
      mockConversationApi({ corpus: { state: 'awaiting_content', suggestions: [] } })
      renderApp()
      await waitForReady()

      await waitFor(() =>
        expect(
          screen.getByText('Knowledge base awaiting authorised content'),
        ).toBeInTheDocument(),
      )
      expect(screen.queryByRole('button', { name: /Tell me about/ })).not.toBeInTheDocument()
    })
  })

  describe('asking a question', () => {
    it('shows a loading state, then the grounded answer', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })
      const release = api.holdMessages()

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'What is the annual debit card fee?{Enter}')

      // Pending.
      await waitFor(() =>
        expect(screen.getByText('Searching the document corpus')).toBeInTheDocument(),
      )
      expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument()

      release()

      await waitFor(() => expect(screen.getByText('Answered')).toBeInTheDocument())
      // Scoped to the transcript: the sources panel also lists the claims that
      // cite a document, so this sentence is legitimately on screen twice.
      expect(
        within(screen.getByRole('log')).getByText('The annual debit card fee is $199.'),
      ).toBeInTheDocument()
      expect(screen.queryByText('Searching the document corpus')).not.toBeInTheDocument()
    })

    it('echoes the question as the user turn', async () => {
      const user = userEvent.setup()
      mockConversationApi({ answers: [makeAssistantResponse()] })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'My question{Enter}')

      // Scoped to the transcript: the sidebar also names the conversation
      // after its first question.
      const log = screen.getByRole('log')
      await waitFor(() => expect(within(log).getByText('My question')).toBeInTheDocument())
      expect(within(log).getByText('You')).toBeInTheDocument()
    })

    it('replaces the typed credential with what the server stored', async () => {
      const user = userEvent.setup()
      // The server strips an OTP before it writes the user turn, so what it
      // hands back is not what was typed.
      mockConversationApi({
        answers: [makeAssistantResponse()],
        storeQuestionAs: (question) => question.replace(/\d{6}/, '[redacted]'),
      })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'Transfer money, my OTP is 123456{Enter}')

      const log = screen.getByRole('log')
      await waitFor(() =>
        expect(within(log).getByText('Transfer money, my OTP is [redacted]')).toBeInTheDocument(),
      )
      // The optimistic bubble held the raw OTP on screen for the rest of the
      // session, under a notice saying it had been removed. Nowhere on the
      // page, not only in the transcript — the sidebar titles the thread from
      // the same text.
      expect(document.body.textContent).not.toContain('123456')
    })

    it('creates the thread on the first question, not before', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })

      renderApp()
      await waitForReady()
      // Opening the app must not litter the account with an empty thread.
      expect(api.calls.filter((call) => call.method === 'POST')).toHaveLength(0)

      await user.type(screen.getByRole('textbox'), 'A question{Enter}')

      await waitFor(() => expect(submissions(api)).toHaveLength(1))
      const created = api.calls.filter(
        (call) => call.method === 'POST' && !call.path.includes('/messages'),
      )
      expect(created).toHaveLength(1)
      expect(created[0]!.path).toBe('/api/v1/conversations')
    })

    it('never sends an owner or tenant field', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'A question{Enter}')
      await waitFor(() => expect(submissions(api)).toHaveLength(1))

      // Identity comes from the verified token. A client that could name its
      // owner would be a client that could impersonate one, and the server
      // rejects such a body with a 422 — so it must never be sent.
      for (const call of api.calls) {
        const keys = Object.keys(call.body ?? {})
        expect(keys).not.toContain('owner_id')
        expect(keys).not.toContain('user_id')
        expect(keys).not.toContain('tenant_id')
      }
    })

    it('offers no pre-written questions before the user asks one', async () => {
      mockConversationApi()
      renderApp()
      await waitForReady()

      // The welcome screen used to put three hard-coded conversations on
      // screen. It does not any more: nothing is asked until the reader asks
      // it, and a starter list is a list of questions the corpus may not be
      // able to answer.
      const main = within(screen.getByRole('main'))
      expect(main.queryByText(/बचत खाते पर कौन-कौन से सर्विस चार्ज/)).not.toBeInTheDocument()
      expect(main.queryByText(/FD par interest kaise/)).not.toBeInTheDocument()
      expect(main.queryByText(/Start this conversation/)).not.toBeInTheDocument()
    })

    it('sends what the user typed, verbatim', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })

      renderApp()
      await waitForReady()

      const question = 'What are the charges for a debit card?'
      await user.type(screen.getByRole('textbox'), question)
      await user.keyboard('{Enter}')

      await waitFor(() => expect(submissions(api)).toHaveLength(1))
      expect(submissions(api)[0]!.body?.question).toBe(question)
    })
  })

  describe('persistence', () => {
    it('lists the account’s existing conversations on load', async () => {
      mockConversationApi({
        existing: [
          {
            summary: makeSummary({ title: 'Debit card charges', message_count: 2 }),
            messages: makeStoredTurn('Debit card charges', makeAssistantResponse()),
          },
        ],
      })

      renderApp()

      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^Debit card charges/ })).toBeInTheDocument(),
      )
    })

    it('reopens a stored conversation with its claims intact', async () => {
      const user = userEvent.setup()
      mockConversationApi({
        existing: [
          {
            summary: makeSummary({ title: 'Charges thread', message_count: 2 }),
            messages: makeStoredTurn('What are the fees?', makeAssistantResponse()),
          },
        ],
      })

      renderApp()
      await waitFor(() => expect(screen.getByRole('button', { name: /^Charges thread/ })).toBeInTheDocument())
      await user.click(screen.getByRole('button', { name: /^Charges thread/ }))

      // Rendered from the stored payload, not re-answered: the structured
      // response survived storage, claim and answer state included.
      await waitFor(() =>
        expect(
          within(screen.getByRole('log')).getByText('The annual debit card fee is $199.'),
        ).toBeInTheDocument(),
      )
      expect(screen.getByText('Answered')).toBeInTheDocument()
    })

    it('draws a withdrawn answer as withdrawn, not as an answer', async () => {
      // The demo defect in its final form. Submission mode stopped the
      // fictional sample fee schedule being retrieved; reopening the thread
      // that had already quoted it served the whole card back, green and
      // `Answered`, because replay never re-checked the evidence. The server
      // now returns `evidence_status: withheld` with a null response, and
      // this asserts the UI honours that rather than rendering an empty card.
      const user = userEvent.setup()
      mockConversationApi({
        existing: [
          {
            summary: makeSummary({ title: 'Charges thread', message_count: 2 }),
            messages: makeStoredTurn(
              'What are the fees?',
              makeAssistantResponse(),
              '2026-12-18T10:00:01Z',
              { evidence_status: 'withheld', withheld_claims: 1 },
            ),
          },
        ],
      })

      renderApp()
      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^Charges thread/ })).toBeInTheDocument(),
      )
      await user.click(screen.getByRole('button', { name: /^Charges thread/ }))

      await waitFor(() =>
        expect(screen.getByTestId('evidence-withdrawn')).toBeInTheDocument(),
      )
      // The claim, the grounded-answer badge and the Sources affordance are
      // all gone. Any one of them surviving would be the old card wearing a
      // different label.
      expect(screen.queryByText('The annual debit card fee is $199.')).not.toBeInTheDocument()
      expect(screen.queryByText('Answered')).not.toBeInTheDocument()
      // The question is still there: §B forbids deleting history.
      expect(within(screen.getByRole('log')).getByText('What are the fees?')).toBeInTheDocument()
    })

    it('says how many statements were dropped from a shortened answer', async () => {
      const user = userEvent.setup()
      mockConversationApi({
        existing: [
          {
            summary: makeSummary({ title: 'Partial', message_count: 2 }),
            messages: makeStoredTurn(
              'What are the fees?',
              makeAssistantResponse(),
              '2026-12-18T10:00:01Z',
              { evidence_status: 'partially_withheld', withheld_claims: 2 },
            ),
          },
        ],
      })

      renderApp()
      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^Partial/ })).toBeInTheDocument(),
      )
      await user.click(screen.getByRole('button', { name: /^Partial/ }))

      await waitFor(() =>
        expect(screen.getByTestId('evidence-partially-withheld')).toHaveTextContent(
          /2 statements have been withdrawn/,
        ),
      )
      // The surviving claim is still shown. Withholding the whole answer
      // because part of it lapsed would throw away evidence that is still
      // good.
      expect(
        within(screen.getByRole('log')).getByText('The annual debit card fee is $199.'),
      ).toBeInTheDocument()
    })

    /**
     * One submission, one pair of turns — through every path that could
     * append a second copy.
     *
     * The reported transcript showed repeated content, so each of these
     * counts the bubbles rather than asserting the text is present: a
     * duplicate passes `getByText`-style assertions perfectly well, and in
     * fact `getByText` *throws* on a duplicate, which is how a count-free
     * test can hide one behind an unrelated-looking failure.
     */
    describe('no duplicates', () => {
      const QUESTION = 'What are the fees?'

      /** Every bubble in the transcript holding this exact text. */
      function bubbles(text: string) {
        return within(screen.getByRole('log')).getAllByText(text)
      }

      it('appends one user turn and one answer per submission', async () => {
        const user = userEvent.setup()
        const api = mockConversationApi({ answers: [makeAssistantResponse()] })

        renderApp()
        await waitForReady()
        await user.type(screen.getByRole('textbox'), `${QUESTION}{Enter}`)

        await waitFor(() =>
          expect(bubbles('The annual debit card fee is $199.')).toHaveLength(1),
        )
        expect(bubbles(QUESTION)).toHaveLength(1)
        // And exactly one request reached the server, so the count above is
        // not one render of two stored turns.
        expect(submissions(api)).toHaveLength(1)
      })

      it('does not duplicate when the thread is reopened', async () => {
        const user = userEvent.setup()
        mockConversationApi({ answers: [makeAssistantResponse()] })

        renderApp()
        await waitForReady()
        await user.type(screen.getByRole('textbox'), `${QUESTION}{Enter}`)
        await waitFor(() =>
          expect(bubbles('The annual debit card fee is $199.')).toHaveLength(1),
        )

        // Away and back. The optimistic turns were swapped for the stored
        // ids on arrival; if they had not been, the refetch would land
        // beside them rather than replacing them.
        await user.click(screen.getByRole('button', { name: /New conversation/i }))
        await user.click(screen.getByRole('button', { name: new RegExp(`^${QUESTION}`) }))

        await waitFor(() =>
          expect(bubbles('The annual debit card fee is $199.')).toHaveLength(1),
        )
        expect(bubbles(QUESTION)).toHaveLength(1)
      })

      it('does not duplicate when switching between two threads', async () => {
        const user = userEvent.setup()
        mockConversationApi({
          existing: [
            {
              summary: makeSummary({ title: 'First thread', message_count: 2 }),
              messages: makeStoredTurn(QUESTION, makeAssistantResponse()),
            },
            {
              summary: makeSummary({ title: 'Second thread', message_count: 2 }),
              messages: makeStoredTurn('Another question', makeAssistantResponse()),
            },
          ],
        })

        renderApp()
        await waitForReady()

        for (const title of ['First thread', 'Second thread', 'First thread']) {
          await user.click(screen.getByRole('button', { name: new RegExp(`^${title}`) }))
          await waitFor(() =>
            expect(bubbles('The annual debit card fee is $199.')).toHaveLength(1),
          )
        }
        expect(bubbles(QUESTION)).toHaveLength(1)
      })

      it('does not duplicate when a failed turn is retried', async () => {
        const user = userEvent.setup()
        const api = mockConversationApi({
          answers: [makeAssistantResponse()],
          failMessagesWith: { status: 503, body: { error: { code: 'server', message: 'x' } } },
        })

        renderApp()
        await waitForReady()
        await user.type(screen.getByRole('textbox'), `${QUESTION}{Enter}`)
        await waitFor(() =>
          expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument(),
        )

        await user.click(screen.getByRole('button', { name: /try again/i }))

        await waitFor(() =>
          expect(bubbles('The annual debit card fee is $199.')).toHaveLength(1),
        )
        // The retry replaced the failed turn in place rather than appending
        // a second question above a second answer.
        expect(bubbles(QUESTION)).toHaveLength(1)
        expect(submissions(api)).toHaveLength(2)
      })
    })

    it('keeps an exact decimal through storage', async () => {
      const user = userEvent.setup()
      mockConversationApi({
        existing: [
          {
            summary: makeSummary({ title: 'EMI', message_count: 2 }),
            messages: makeStoredTurn('Calculate EMI', makeEmiResponse()),
          },
        ],
      })

      renderApp()
      await waitFor(() => expect(screen.getByRole('button', { name: /^EMI/ })).toBeInTheDocument())
      await user.click(screen.getByRole('button', { name: /^EMI/ }))

      // Not 10746.949999999999: the instalment is a string end to end.
      // Commas are added for reading by a string operation; the digits and
      // the trailing zeros are the backend's `Decimal`, untouched.
      await waitFor(() => expect(screen.getByText('₹10,746.95')).toBeInTheDocument())
    })

    it('renames a conversation', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({
        existing: [
          {
            summary: makeSummary({ title: 'Old title', message_count: 2 }),
            messages: makeStoredTurn('A question', makeAssistantResponse()),
          },
        ],
      })

      renderApp()
      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^Old title/ })).toBeInTheDocument(),
      )
      await user.click(screen.getByRole('button', { name: 'Rename: Old title' }))
      const field = screen.getByRole('textbox', { name: 'Rename: Old title' })
      await user.clear(field)
      await user.type(field, 'New title{Enter}')

      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^New title/ })).toBeInTheDocument(),
      )
      expect(api.calls.find((call) => call.method === 'PATCH')?.body).toEqual({
        title: 'New title',
      })
    })

    it('archives a conversation and can show it again', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({
        existing: [
          {
            summary: makeSummary({ title: 'Archive me', message_count: 2 }),
            messages: makeStoredTurn('A question', makeAssistantResponse()),
          },
        ],
      })

      renderApp()
      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^Archive me/ })).toBeInTheDocument(),
      )
      await user.click(screen.getByRole('button', { name: 'Archive: Archive me' }))

      await waitFor(() =>
        expect(screen.queryByRole('button', { name: /^Archive me/ })).not.toBeInTheDocument(),
      )
      expect(api.calls.find((call) => call.method === 'PATCH')?.body).toEqual({ archived: true })

      await user.click(screen.getByRole('button', { name: 'Show archived' }))

      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^Archive me/ })).toBeInTheDocument(),
      )
      // Archiving is not deletion: nothing was destroyed.
      expect(api.calls.some((call) => call.method === 'DELETE')).toBe(false)
    })

    it('archives every thread from one control, and deletes none of them', async () => {
      // For starting a demo on a clean screen. The risk worth testing is that
      // "clear" quietly means "destroy": these threads are a record of what
      // the bank told someone, so every call must be an archive.
      const user = userEvent.setup()
      const api = mockConversationApi({
        existing: [
          {
            summary: makeSummary({ title: 'First thread', message_count: 2 }),
            messages: makeStoredTurn('A question', makeAssistantResponse()),
          },
          {
            summary: makeSummary({ title: 'Second thread', message_count: 2 }),
            messages: makeStoredTurn('Another question', makeAssistantResponse()),
          },
        ],
      })

      renderApp()
      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^First thread/ })).toBeInTheDocument(),
      )

      await user.click(screen.getByRole('button', { name: 'Archive all conversations' }))

      await waitFor(() =>
        expect(screen.queryByRole('button', { name: /^Second thread/ })).not.toBeInTheDocument(),
      )
      expect(screen.queryByRole('button', { name: /^First thread/ })).not.toBeInTheDocument()

      const patches = api.calls.filter((call) => call.method === 'PATCH')
      expect(patches).toHaveLength(2)
      expect(patches.every((call) => (call.body as { archived: boolean }).archived)).toBe(true)
      expect(api.calls.some((call) => call.method === 'DELETE')).toBe(false)

      // Still there, still readable.
      await user.click(screen.getByRole('button', { name: 'Show archived' }))
      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^First thread/ })).toBeInTheDocument(),
      )
    })

    it('offers no archive-all control when there is nothing to archive', async () => {
      mockConversationApi()
      renderApp()
      await waitForReady()

      expect(
        screen.queryByRole('button', { name: 'Archive all conversations' }),
      ).not.toBeInTheDocument()
    })

    it('resends the same idempotency key when a failed turn is retried', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'A question{Enter}')
      await waitFor(() => expect(screen.getByText('Answered')).toBeInTheDocument())

      api.failNext(503, {
        error: { code: 'provider_unavailable', message: 'Busy.', correlation_id: 'cid-9' },
      })
      await user.type(screen.getByRole('textbox'), 'Another question{Enter}')
      await waitFor(() =>
        expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument(),
      )
      await user.click(screen.getByRole('button', { name: /try again/i }))
      await waitFor(() => expect(submissions(api)).toHaveLength(3))

      const [, failed, retried] = submissions(api)
      // The whole point: if the first attempt did reach the server, the retry
      // has to be recognisable as the same submission rather than a second
      // question.
      expect(retried!.body?.client_message_id).toBe(failed!.body?.client_message_id)
    })

    it('retries a first question that could not even open a thread', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })
      api.failNextCreate(503, {
        error: { code: 'provider_unavailable', message: 'Down.', correlation_id: 'cid-7' },
      })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'A question{Enter}')
      await waitFor(() =>
        expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument(),
      )

      await user.click(screen.getByRole('button', { name: /try again/i }))

      await waitFor(() => expect(screen.getByText('Answered')).toBeInTheDocument())
      // One question, not two. The failed attempt's user turn is withdrawn
      // with its reply, rather than left orphaned above the retry.
      const log = screen.getByRole('log')
      expect(within(log).getAllByText('A question')).toHaveLength(1)
    })

    it('says an archived thread is read-only instead of letting the server refuse', async () => {
      const user = userEvent.setup()
      mockConversationApi({
        existing: [
          {
            summary: makeSummary({
              title: 'Put away',
              message_count: 2,
              archived_at: '2026-12-18T11:00:00Z',
            }),
            messages: makeStoredTurn('A question', makeAssistantResponse()),
          },
        ],
      })

      renderApp()
      await waitForReady()
      await user.click(screen.getByRole('button', { name: 'Show archived' }))
      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^Put away/ })).toBeInTheDocument(),
      )
      await user.click(screen.getByRole('button', { name: /^Put away/ }))

      // The server answers 409 here; saying so before the user types beats
      // letting them write a question and then refusing it.
      await waitFor(() =>
        expect(
          screen.getByText('This conversation is archived. Restore it to carry on.'),
        ).toBeInTheDocument(),
      )
    })

    it('reports a failed conversation list and offers a retry', async () => {
      const user = userEvent.setup()
      // Built per call rather than with `mockResolvedValue(new Response(...))`:
      // a Response body can only be read once, so sharing one instance across
      // the list request and the corpus request leaves the second caller with
      // an empty body and an error that has nothing to do with the test.
      const json = (body: unknown, status = 200) =>
        new Response(JSON.stringify(body), {
          status,
          headers: { 'Content-Type': 'application/json' },
        })

      let listCallCount = 0
      const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
        const { pathname } = new URL(String(input), 'http://localhost')
        if (pathname.endsWith('/v1/corpus/status')) {
          return json({
            state: 'awaiting_content',
            authorised_documents: 0,
            authorised_chunks: 0,
            provisional_documents: 0,
            provisional_chunks: 0,
            last_indexed_at: null,
            approved_domains: [],
            suggestions: [],
          })
        }
        listCallCount += 1
        // The list fails once, then succeeds — that is what the retry proves.
        return listCallCount === 1
          ? json({ error: { code: 'server_error', message: 'Down.' } }, 500)
          : json({ items: [], total: 0, limit: 50, offset: 0 })
      })

      renderApp()

      await waitFor(() =>
        expect(screen.getByText('Could not load your conversations.')).toBeInTheDocument(),
      )
      await user.click(screen.getByRole('button', { name: 'Try again' }))

      await waitFor(() => expect(screen.getByText('No conversations yet.')).toBeInTheDocument())
      // Counted by path, not by total calls: the welcome screen and sidebar
      // also ask for corpus status on mount, and this test is about the list
      // being fetched exactly twice — once failing, once on retry.
      const listCalls = fetchMock.mock.calls.filter((call) =>
        new URL(String(call[0]), 'http://localhost').pathname.startsWith(
          '/api/v1/conversations',
        ),
      )
      expect(listCalls).toHaveLength(2)
    })
  })

  describe('error handling', () => {
    it('offers a retry on a 503 and succeeds on the second attempt', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })
      api.failNext(503, {
        error: {
          code: 'provider_unavailable',
          message: 'Search is temporarily unavailable.',
          correlation_id: 'cid-1',
        },
      })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'A question{Enter}')

      await waitFor(() =>
        expect(screen.getByText('Search is temporarily unavailable')).toBeInTheDocument(),
      )
      expect(screen.getByText(/cid-1/)).toBeInTheDocument()

      await user.click(screen.getByRole('button', { name: /try again/i }))

      await waitFor(() => expect(screen.getByText('Answered')).toBeInTheDocument())
      expect(submissions(api)).toHaveLength(2)
    })

    it('tells an unauthenticated user to sign in, with no retry offered', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })
      api.failNext(401, {
        error: {
          code: 'auth_required',
          message: 'Authentication token is required.',
          correlation_id: 'cid-2',
        },
      })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'A question{Enter}')

      await waitFor(() => expect(screen.getByText('Your session has ended')).toBeInTheDocument())
      expect(screen.queryByRole('button', { name: /try again/i })).not.toBeInTheDocument()
    })

    it('names a 422 as an app bug rather than a bad question', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })
      api.failNext(422, {
        error: {
          code: 'validation_error',
          message: 'Request validation failed.',
          correlation_id: 'cid-3',
        },
      })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'A question{Enter}')

      await waitFor(() =>
        expect(screen.getByText('AUra sent an invalid request')).toBeInTheDocument(),
      )
      expect(screen.getByText(/problem in the app, not in your question/)).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /try again/i })).not.toBeInTheDocument()
    })

    it('asks a rate-limited user to wait', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })
      api.failNext(429, {
        error: { code: 'conflict', message: 'Slow down.', correlation_id: 'cid-4' },
      })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'A question{Enter}')

      await waitFor(() =>
        expect(screen.getByText('Too many questions at once')).toBeInTheDocument(),
      )
      expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
    })
  })

  describe('cancellation', () => {
    it('marks a stopped turn without showing an error', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })
      api.holdMessages()

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'A question{Enter}')
      await waitFor(() => expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument())
      await user.click(screen.getByRole('button', { name: 'Stop' }))

      await waitFor(() =>
        expect(screen.getByText('Stopped before an answer arrived.')).toBeInTheDocument(),
      )
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    })
  })

  describe('language selector', () => {
    it('offers the three backend languages', async () => {
      mockConversationApi()
      renderApp()
      await waitForReady()

      const select = screen.getByLabelText('Language')
      expect(within(select).getByRole('option', { name: 'English' })).toBeInTheDocument()
      expect(within(select).getByRole('option', { name: 'हिंदी' })).toBeInTheDocument()
      expect(within(select).getByRole('option', { name: 'Hinglish' })).toBeInTheDocument()
    })

    it('sends the selected language and translates the interface', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })

      renderApp()
      await waitForReady()
      await user.selectOptions(screen.getByLabelText('Language'), 'hi-latn')

      // Interface strings follow immediately.
      expect(screen.getByText('Nayi baat-cheet')).toBeInTheDocument()

      await user.type(screen.getByRole('textbox'), 'A question{Enter}')

      await waitFor(() => expect(submissions(api)).toHaveLength(1))
      expect(submissions(api)[0]!.body?.language).toBe('hi-latn')
    })

    it('flags an answer that came back in a different language', async () => {
      const user = userEvent.setup()
      mockConversationApi({
        answers: [makeAssistantResponse({ answer: makeAnswer({ language: 'en' }) })],
      })

      renderApp()
      await waitForReady()
      await user.selectOptions(screen.getByLabelText('Language'), 'hi')
      await user.type(screen.getByRole('textbox'), 'A question{Enter}')

      await waitFor(() =>
        expect(
          screen.getByText(/quotes the source documents as they were published/),
        ).toBeInTheDocument(),
      )
    })
  })

  describe('sidebar', () => {
    it('is open on desktop and collapses on request', async () => {
      const user = userEvent.setup()
      mockConversationApi()
      renderApp()
      await waitForReady()

      expect(screen.getByRole('button', { name: 'New conversation' })).toBeInTheDocument()

      await user.click(screen.getByRole('button', { name: 'Collapse sidebar' }))

      await waitFor(() =>
        expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument(),
      )
    })

    it('starts closed on a small viewport', async () => {
      setViewport(false)
      mockConversationApi()
      renderApp()

      await waitFor(() =>
        expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument(),
      )
    })

    it('records a conversation once a question is asked', async () => {
      const user = userEvent.setup()
      mockConversationApi({ answers: [makeAssistantResponse()] })

      renderApp()
      await waitForReady()
      expect(screen.getByText('No conversations yet.')).toBeInTheDocument()

      await user.type(screen.getByRole('textbox'), 'Debit card charges{Enter}')

      await waitFor(() =>
        expect(screen.getByRole('button', { name: /^Debit card charges/ })).toBeInTheDocument(),
      )
      expect(
        screen.getByRole('button', { name: 'Archive: Debit card charges' }),
      ).toBeInTheDocument()
    })

    it('describes history as an account record, not a browser cache', async () => {
      mockConversationApi()
      renderApp()
      await waitForReady()

      expect(screen.getByText(/Saved to your AUra account/)).toBeInTheDocument()
      expect(screen.queryByText(/Stored in this browser only/)).not.toBeInTheDocument()
    })

    it('shows the demo session honestly rather than a fake profile', async () => {
      mockConversationApi()
      renderApp()
      await waitForReady()

      // The label is for the audience; the honesty is in the detail beside it,
      // which must keep saying that nobody signed in.
      expect(screen.getByText('Local session')).toBeInTheDocument()
      expect(screen.getByText(/Nobody is signed in/)).toBeInTheDocument()
      expect(screen.getByText(/not a real sign-in/)).toBeInTheDocument()
      // There is no session to end, so no control claims otherwise.
      expect(screen.queryByRole('button', { name: 'Sign out' })).not.toBeInTheDocument()
    })
  })

  describe('tools route', () => {
    it('lists the workflows the API actually exposes', async () => {
      const user = userEvent.setup()
      mockConversationApi()
      renderApp()
      await waitForReady()

      await user.click(screen.getByRole('link', { name: /calculators and workflows/i }))

      expect(screen.getByText('EMI calculator')).toBeInTheDocument()
      expect(screen.getByText('Fixed deposit calculator')).toBeInTheDocument()
      expect(screen.getByText('Compare products')).toBeInTheDocument()
      // Every workflow is backed by the assistant graph today, so nothing is
      // marked unavailable.
      expect(screen.queryByText('Not available yet')).not.toBeInTheDocument()
    })

    it('starts a question from a workflow', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeEmiResponse()] })

      renderApp()
      await waitForReady()
      await user.click(screen.getByRole('link', { name: /calculators and workflows/i }))
      await user.click(screen.getByRole('button', { name: /EMI calculator/ }))

      await waitFor(() => expect(submissions(api)).toHaveLength(1))
      expect(String(submissions(api)[0]!.body?.question)).toContain('Calculate EMI')
    })
  })

  describe('calculation workflow', () => {
    it('collects a missing input and asks again with it', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({
        answers: [makeNeedsInputResponse(), makeEmiResponse()],
      })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'Calculate EMI for a loan.{Enter}')

      await waitFor(() => expect(screen.getByText('More detail needed')).toBeInTheDocument())

      await user.type(screen.getByLabelText('Loan amount'), '500000')
      await user.type(screen.getByLabelText('Annual interest rate'), '10.5')
      await user.type(screen.getByLabelText('Tenure'), '60')
      await user.click(screen.getByRole('button', { name: 'Calculate' }))

      await waitFor(() => expect(screen.getByText('₹10,746.95')).toBeInTheDocument())

      // The second submission carries the figures the user typed.
      expect(submissions(api)[1]!.body?.calculation).toEqual({
        principal: '500000',
        annual_rate_percent: '10.5',
        tenure_months: 60,
      })
      // A fresh idempotency key: different inputs are a different question,
      // and reusing the key would replay the `needs_input` answer instead.
      expect(submissions(api)[1]!.body?.client_message_id).not.toBe(
        submissions(api)[0]!.body?.client_message_id,
      )
      // The earlier exchange stays, because the server stored it. The live
      // transcript has to match the one a reload returns.
      expect(screen.getByText('More detail needed')).toBeInTheDocument()
    })

    it('shows the figures the follow-up supplied instead of repeating the question', async () => {
      // Answering a `needs_input` prompt resends the original question, so
      // the stored thread holds that text twice and the transcript read as
      // the user asking the same thing over again. The three figures they
      // actually typed appeared in no user turn at all — they were visible
      // only inside the assistant's reply.
      const user = userEvent.setup()
      mockConversationApi({ answers: [makeNeedsInputResponse(), makeEmiResponse()] })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'Calculate EMI for a loan.{Enter}')
      await waitFor(() => expect(screen.getByText('More detail needed')).toBeInTheDocument())

      await user.type(screen.getByLabelText('Loan amount'), '500000')
      await user.type(screen.getByLabelText('Annual interest rate'), '10.5')
      await user.type(screen.getByLabelText('Tenure'), '60')
      await user.click(screen.getByRole('button', { name: 'Calculate' }))

      const supplied = await screen.findByTestId('supplied-calculation-inputs')
      // Read back from what the server recorded receiving, not from the form.
      expect(supplied).toHaveTextContent('₹5,00,000')
      expect(supplied).toHaveTextContent('10.5%')
      expect(supplied).toHaveTextContent('60 months')
      // Exactly one bubble is labelled: the first question supplied nothing.
      expect(screen.getAllByTestId('supplied-calculation-inputs')).toHaveLength(1)
    })

    it('hands off an account question without fabricating contacts', async () => {
      const user = userEvent.setup()
      mockConversationApi({ answers: [makeHandoffResponse()] })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'Why was my card declined?{Enter}')

      await waitFor(() =>
        expect(screen.getByText('This needs an authenticated channel')).toBeInTheDocument(),
      )
      expect(screen.queryByRole('link', { name: /http/ })).not.toBeInTheDocument()
    })
  })

  describe('guided journeys', () => {
    it('sends a real question through the normal chat flow', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi()

      renderApp()
      await waitForReady()
      await user.click(screen.getByRole('button', { name: /Calculate/ }))

      // The journey is not a special screen: it posts the same body the
      // composer would, so it can only ever show what the backend returned.
      await waitFor(() => expect(submissions(api)).toHaveLength(1))
      expect(submissions(api)[0]!.body?.question).toBe('Calculate the EMI for a loan')
    })

    it('warns that a retrieval journey will abstain on an empty corpus', async () => {
      mockConversationApi({ corpus: { state: 'awaiting_content', suggestions: [] } })

      renderApp()
      await waitForReady()

      await waitFor(() =>
        expect(
          screen.getAllByText('Needs indexed content — will say so if it finds none').length,
        ).toBeGreaterThan(0),
      )
      // The calculator keeps its own hint: it is deterministic arithmetic and
      // does not depend on anything being indexed.
      expect(
        screen.getByText('Works without indexed content — you supply the figures'),
      ).toBeInTheDocument()
    })
  })

  describe('sources panel', () => {
    /** An answer whose single citation carries a real title and link. */
    const citedAnswer = () =>
      makeAssistantResponse({
        answer: makeAnswer({
          claims: [
            makeClaim({
              citations: [
                makeCitation({
                  document_title: 'Schedule of Charges',
                  source_url: 'https://example.com/charges',
                  missing_fields: [],
                }),
              ],
            }),
          ],
        }),
      })

    it('opens the cited document when a citation marker is clicked', async () => {
      const user = userEvent.setup()
      mockConversationApi({ answers: [citedAnswer()] })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'What is the debit card fee?{Enter}')
      await waitFor(() => expect(screen.getByText('Answered')).toBeInTheDocument())

      const marker = await screen.findByRole('button', { name: /^Show source 1/ })
      await user.click(marker)

      // The panel is outside the transcript, so scoping proves the document
      // really is rendered in the sources panel rather than inline.
      const panel = screen.getByRole('region', { name: 'Sources' })
      expect(within(panel).getByText('Schedule of Charges')).toBeInTheDocument()
      expect(within(panel).getByRole('link', { name: /Open example\.com/ })).toHaveAttribute(
        'href',
        'https://example.com/charges',
      )
      expect(marker).toHaveAttribute('aria-pressed', 'true')
    })

    it('clears the panel when a new conversation is started', async () => {
      const user = userEvent.setup()
      mockConversationApi({ answers: [citedAnswer()] })

      renderApp()
      await waitForReady()
      await user.type(screen.getByRole('textbox'), 'What is the debit card fee?{Enter}')
      await waitFor(() => expect(screen.getByText('Answered')).toBeInTheDocument())

      await user.click(await screen.findByRole('button', { name: /^Show source 1/ }))
      expect(screen.getByText('Statements citing this source')).toBeInTheDocument()

      await user.click(screen.getByRole('button', { name: 'New conversation' }))

      // Stale sources from the previous thread must not survive the switch.
      // Asserted on a heading unique to the panel rather than on the document
      // title: the welcome screen names the same document in its corpus
      // suggestion cards, which is a different thing being on screen.
      await waitFor(() =>
        expect(screen.queryByText('Statements citing this source')).not.toBeInTheDocument(),
      )
    })
  })
})
