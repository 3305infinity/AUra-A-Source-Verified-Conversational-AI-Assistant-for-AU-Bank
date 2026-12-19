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

    it('offers the suggested prompts', async () => {
      mockConversationApi()
      renderApp()
      await waitForReady()

      expect(
        screen.getByRole('button', { name: 'What are the different savings accounts?' }),
      ).toBeInTheDocument()
      expect(
        screen.getByRole('button', { name: 'Compare savings account options.' }),
      ).toBeInTheDocument()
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
      expect(screen.getByText('The annual debit card fee is $199.')).toBeInTheDocument()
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

    it('sends a suggested prompt verbatim', async () => {
      const user = userEvent.setup()
      const api = mockConversationApi({ answers: [makeAssistantResponse()] })

      renderApp()
      await waitForReady()
      await user.click(
        screen.getByRole('button', { name: 'What documents are required for a personal loan?' }),
      )

      await waitFor(() => expect(submissions(api)).toHaveLength(1))
      expect(submissions(api)[0]!.body?.question).toBe(
        'What documents are required for a personal loan?',
      )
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
        expect(screen.getByText('The annual debit card fee is $199.')).toBeInTheDocument(),
      )
      expect(screen.getByText('Answered')).toBeInTheDocument()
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
      await waitFor(() => expect(screen.getByText('10746.95')).toBeInTheDocument())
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
      const fetchMock = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValueOnce(
          new Response(JSON.stringify({ error: { code: 'server_error', message: 'Down.' } }), {
            status: 500,
            headers: { 'Content-Type': 'application/json' },
          }),
        )
        .mockResolvedValue(
          new Response(JSON.stringify({ items: [], total: 0, limit: 50, offset: 0 }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        )

      renderApp()

      await waitFor(() =>
        expect(screen.getByText('Could not load your conversations.')).toBeInTheDocument(),
      )
      await user.click(screen.getByRole('button', { name: 'Try again' }))

      await waitFor(() => expect(screen.getByText('No conversations yet.')).toBeInTheDocument())
      expect(fetchMock).toHaveBeenCalledTimes(2)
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

    it('shows the development session honestly rather than a fake profile', async () => {
      mockConversationApi()
      renderApp()
      await waitForReady()

      expect(screen.getByText('Development session')).toBeInTheDocument()
      expect(screen.getByText('Local proxy identity — not a real sign-in')).toBeInTheDocument()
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

      await waitFor(() => expect(screen.getByText('10746.95')).toBeInTheDocument())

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
})
