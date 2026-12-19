import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { stringsFor } from '@/lib/i18n'

import { AnswerFeedback } from './AnswerFeedback'

/**
 * Feedback is a small control with a large blast radius.
 *
 * It is the one free-text field attached to a banking answer, which makes it
 * the likeliest place in the product for a user to type an OTP or a card
 * number. The server refuses such a comment outright rather than redacting
 * it, and these tests are about what the user sees when it does — along with
 * the two honesty claims the control makes: that one answer carries one
 * opinion, and that feedback does not become banking content.
 *
 * Deliberately not tested: that each button renders its label, or that the
 * Tailwind classes are present.
 */

const EN = stringsFor('en')
const MESSAGE_ID = '11111111-1111-4111-8111-111111111111'

function stored(overrides: Record<string, unknown> = {}) {
  return {
    id: '22222222-2222-4222-8222-222222222222',
    message_id: MESSAGE_ID,
    conversation_id: '33333333-3333-4333-8333-333333333333',
    rating: 'not_helpful',
    reason: 'missing_information',
    comment: null,
    answer_status: 'completed',
    answer_intent: 'faq',
    answer_language: 'en',
    cited_source_version_ids: null,
    withdrawn_at: null,
    created_at: '2026-12-18T10:00:00Z',
    updated_at: '2026-12-18T10:00:00Z',
    ...overrides,
  }
}

/** Routes the component's calls. `existing` is what GET returns. */
function mockApi(options: { existing?: unknown; putStatus?: number; putBody?: unknown } = {}) {
  const calls: { url: string; method: string; body: unknown }[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null })

    const json = (value: unknown, status = 200) =>
      new Response(status === 204 ? null : JSON.stringify(value), {
        status,
        headers: { 'content-type': 'application/json' },
      })

    if (method === 'GET') {
      return options.existing ? json(options.existing) : json({ error: {} }, 404)
    }
    if (method === 'PUT') {
      const status = options.putStatus ?? 201
      return status >= 400
        ? json(options.putBody ?? { error: { message: 'refused' } }, status)
        : json(options.putBody ?? stored(), status)
    }
    if (method === 'DELETE') return new Response(null, { status: 204 })
    throw new Error(`unexpected request: ${method} ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('AnswerFeedback', () => {
  it('records a helpful rating in one click, without demanding a reason', async () => {
    const calls = mockApi()
    render(<AnswerFeedback messageId={MESSAGE_ID} strings={EN} />)

    await userEvent.click(screen.getByRole('button', { name: EN.feedbackHelpful }))

    await waitFor(() => expect(screen.getByText(EN.feedbackThanks)).toBeInTheDocument())
    const put = calls.find((call) => call.method === 'PUT')
    expect(put?.body).toEqual({ rating: 'helpful' })
  })

  it('collects a reason and a comment before sending a negative rating', async () => {
    const calls = mockApi()
    render(<AnswerFeedback messageId={MESSAGE_ID} strings={EN} />)

    await userEvent.click(screen.getByRole('button', { name: EN.feedbackNotHelpful }))
    await userEvent.click(screen.getByRole('button', { name: EN.feedbackReasonMissing }))
    await userEvent.type(
      screen.getByLabelText(EN.feedbackCommentLabel),
      'The fee for the second year is missing.',
    )
    await userEvent.click(screen.getByRole('button', { name: EN.feedbackSubmit }))

    await waitFor(() => expect(screen.getByText(EN.feedbackThanks)).toBeInTheDocument())
    const put = calls.find((call) => call.method === 'PUT')
    expect(put?.body).toEqual({
      rating: 'not_helpful',
      reason: 'missing_information',
      comment: 'The fee for the second year is missing.',
    })
  })

  it('warns against typing a credential before the box is used', async () => {
    // The server refuses such a comment outright. Saying so first is kinder
    // than refusing afterwards, and it is the only part of this that happens
    // before the value has been typed anywhere.
    mockApi()
    render(<AnswerFeedback messageId={MESSAGE_ID} strings={EN} />)

    await userEvent.click(screen.getByRole('button', { name: EN.feedbackNotHelpful }))

    expect(screen.getByText(/do not include an OTP/i)).toBeInTheDocument()
  })

  it('shows the refusal and keeps what the user typed when a comment is rejected', async () => {
    // Clearing the box would make the user retype a paragraph to find out
    // which part was the problem.
    mockApi({
      putStatus: 422,
      putBody: {
        error: {
          code: 'validation_error',
          message: 'The comment appears to contain a one-time password.',
          correlation_id: 'c-1',
        },
      },
    })
    render(<AnswerFeedback messageId={MESSAGE_ID} strings={EN} />)

    await userEvent.click(screen.getByRole('button', { name: EN.feedbackNotHelpful }))
    await userEvent.type(screen.getByLabelText(EN.feedbackCommentLabel), 'my otp is 448190')
    await userEvent.click(screen.getByRole('button', { name: EN.feedbackSubmit }))

    await waitFor(() =>
      expect(screen.getByText(/one-time password/i)).toBeInTheDocument(),
    )
    expect(screen.getByLabelText(EN.feedbackCommentLabel)).toHaveValue('my otp is 448190')
    expect(screen.queryByText(EN.feedbackThanks)).not.toBeInTheDocument()
  })

  it('shows feedback already given rather than asking again', async () => {
    mockApi({ existing: stored() })
    render(<AnswerFeedback messageId={MESSAGE_ID} strings={EN} />)

    await waitFor(() => expect(screen.getByText(EN.feedbackThanks)).toBeInTheDocument())
    expect(screen.queryByRole('button', { name: EN.feedbackHelpful })).not.toBeInTheDocument()
  })

  it('lets feedback be withdrawn', async () => {
    const calls = mockApi({ existing: stored() })
    render(<AnswerFeedback messageId={MESSAGE_ID} strings={EN} />)

    await waitFor(() => expect(screen.getByText(EN.feedbackThanks)).toBeInTheDocument())
    await userEvent.click(screen.getByRole('button', { name: EN.feedbackWithdraw }))

    await waitFor(() => expect(screen.getByText(EN.feedbackWithdrawn)).toBeInTheDocument())
    expect(calls.some((call) => call.method === 'DELETE')).toBe(true)
  })

  it('says feedback is not treated as banking content', async () => {
    // A user who marks an answer wrong may reasonably believe they have
    // corrected it. They have not, and the control should not imply they have.
    mockApi({ existing: stored() })
    render(<AnswerFeedback messageId={MESSAGE_ID} strings={EN} />)

    await waitFor(() =>
      expect(screen.getByText(/never becomes training data/i)).toBeInTheDocument(),
    )
  })

  it('asks in the language the interface is in', async () => {
    mockApi()
    const hindi = stringsFor('hi')
    render(<AnswerFeedback messageId={MESSAGE_ID} strings={hindi} />)

    expect(screen.getByText(hindi.feedbackPrompt)).toBeInTheDocument()
    expect(screen.queryByText(EN.feedbackPrompt)).not.toBeInTheDocument()
  })
})
