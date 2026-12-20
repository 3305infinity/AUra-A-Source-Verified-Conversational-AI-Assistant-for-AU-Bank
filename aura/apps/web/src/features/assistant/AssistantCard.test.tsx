import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import {
  makeAnswer,
  makeAssistantResponse,
  makeComparisonResponse,
  makeEmiResponse,
  makeHandoffResponse,
  makeNeedsInputResponse,
} from '@/test/factories'
import type { AssistantResponse } from '@/lib/api/assistantTypes'

import { AssistantCard } from './AssistantCard'

function renderCard(response: AssistantResponse, isSending = false) {
  const onSubmitCalculation = vi.fn()
  render(
    <AssistantCard
      response={response}
      requestedLanguage="en"
      isSending={isSending}
      onSubmitCalculation={onSubmitCalculation}
    />,
  )
  return { onSubmitCalculation }
}

describe('AssistantCard', () => {
  describe('routing disclosure', () => {
    it('names the workflow and the rule that chose it', () => {
      renderCard(makeAssistantResponse())

      expect(screen.getByText(/General question/)).toBeInTheDocument()
      expect(screen.getByText(/published product information/)).toBeInTheDocument()
    })

    it('states the workflow status', () => {
      renderCard(makeAssistantResponse())
      expect(screen.getByText('Completed')).toBeInTheDocument()
    })

    it('shows one status badge when the workflow and answer agree', () => {
      renderCard(
        makeAssistantResponse({
          status: 'insufficient_evidence',
          answer: makeAnswer({ state: 'insufficient_evidence', claims: [] }),
        }),
      )

      expect(screen.getAllByText('Not enough evidence')).toHaveLength(1)
    })

    it('shows both badges when the workflow and answer disagree', () => {
      renderCard(
        makeAssistantResponse({
          status: 'completed',
          answer: makeAnswer({ state: 'partial' }),
        }),
      )

      expect(screen.getByText('Completed')).toBeInTheDocument()
      expect(screen.getByText('Partial answer')).toBeInTheDocument()
    })

    it('does not print the answer twice when message restates it', () => {
      // The backend sets `message` to `answer.text` for evidence-backed
      // workflows, and `answer.text` is the claim sentences concatenated.
      renderCard(
        makeAssistantResponse({
          message: 'The annual debit card fee is $199.',
          answer: makeAnswer({ text: 'The annual debit card fee is $199.' }),
        }),
      )

      expect(screen.getAllByText('The annual debit card fee is $199.')).toHaveLength(1)
    })

    it('still shows a message that adds something the answer does not', () => {
      renderCard(
        makeAssistantResponse({
          message: 'Two products matched; the closest is shown.',
          answer: makeAnswer({ text: 'The annual debit card fee is $199.' }),
        }),
      )

      expect(
        screen.getByText('Two products matched; the closest is shown.'),
      ).toBeInTheDocument()
    })
  })

  describe('grounded answers', () => {
    it('delegates citations to the answer card', async () => {
      const user = userEvent.setup()
      renderCard(makeAssistantResponse())

      // The claim and its citation disclosure come from AnswerCard.
      expect(screen.getByText('Answered')).toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: /1 source/i }))
      expect(screen.getByText('Untitled document')).toBeInTheDocument()
    })

    it('does not invent retrieval diagnostics when none were returned', async () => {
      const user = userEvent.setup()
      renderCard(makeAssistantResponse({ retrieval_assessment: null }))

      await user.click(screen.getByRole('button', { name: /how this was retrieved/i }))

      expect(
        screen.getByText('Retrieval diagnostics were not requested for this question.'),
      ).toBeInTheDocument()
      // No fabricated scores.
      expect(screen.queryByText('sufficient')).not.toBeInTheDocument()
    })
  })

  describe('EMI calculation', () => {
    it('renders the backend figures with every digit intact', () => {
      renderCard(makeEmiResponse())

      // Grouped for reading, never re-rounded. The digits and the trailing
      // zeros are exactly what the backend's `Decimal` produced — note
      // `₹6,44,817.00`, not `644817` and not `6,44,817`. The grouping is a
      // string operation (`lib/money.ts`); nothing here went through
      // `Number`, which is where `10746.949999999999` would come from.
      expect(screen.getByText('₹10,746.95')).toBeInTheDocument()
      expect(screen.getByText('₹5,00,000.00')).toBeInTheDocument()
      expect(screen.getByText('₹6,44,817.00')).toBeInTheDocument()
      expect(screen.getByText('₹1,44,817.00')).toBeInTheDocument()
      expect(screen.getByText('10.5% p.a.')).toBeInTheDocument()
      expect(screen.getByText('60 months')).toBeInTheDocument()
    })

    it('warns that the rate is not an AU Bank rate', () => {
      renderCard(makeEmiResponse())

      expect(screen.getByText('Assumptions and limits')).toBeInTheDocument()
      expect(screen.getByText(/NOT an AU Bank rate/)).toBeInTheDocument()
    })

    it('flags inputs that were read out of the question', () => {
      renderCard(makeEmiResponse())

      expect(screen.getByText(/Read from your question/)).toBeInTheDocument()
      expect(screen.getByText(/Check these are what you meant/)).toBeInTheDocument()
    })

    it('shows no calculation block when the backend returned none', () => {
      renderCard(makeAssistantResponse())

      expect(screen.queryByText('EMI per month')).not.toBeInTheDocument()
      expect(screen.queryByText('Maturity amount')).not.toBeInTheDocument()
    })
  })

  describe('needs_input', () => {
    it('collects the missing values and resends them as strings', async () => {
      const user = userEvent.setup()
      const { onSubmitCalculation } = renderCard(makeNeedsInputResponse())

      expect(screen.getByText('More detail needed')).toBeInTheDocument()

      await user.type(screen.getByLabelText('Loan amount'), '500000')
      await user.type(screen.getByLabelText('Annual interest rate'), '10.5')
      await user.type(screen.getByLabelText('Tenure'), '60')
      await user.click(screen.getByRole('button', { name: 'Calculate' }))

      expect(onSubmitCalculation).toHaveBeenCalledWith({
        // Decimals stay strings so the server parses them at full precision.
        principal: '500000',
        annual_rate_percent: '10.5',
        tenure_months: 60,
        compounding: null,
      })
    })

    it('will not submit until every required value is present', async () => {
      const user = userEvent.setup()
      const { onSubmitCalculation } = renderCard(makeNeedsInputResponse())

      await user.type(screen.getByLabelText('Loan amount'), '500000')

      expect(screen.getByRole('button', { name: 'Calculate' })).toBeDisabled()
      await user.click(screen.getByRole('button', { name: 'Calculate' }))
      expect(onSubmitCalculation).not.toHaveBeenCalled()
    })

    it('offers compounding only for a fixed deposit', () => {
      renderCard(makeNeedsInputResponse({ intent: 'fd_calculation' }))
      expect(screen.getByLabelText('Compounding')).toBeInTheDocument()
    })

    it('omits compounding for a loan', () => {
      renderCard(makeNeedsInputResponse())
      expect(screen.queryByLabelText('Compounding')).not.toBeInTheDocument()
    })

    it('disables the form while a request is in flight', () => {
      renderCard(makeNeedsInputResponse(), true)
      expect(screen.getByLabelText('Loan amount')).toBeDisabled()
    })

    it('states that AUra will not assume a rate', () => {
      renderCard(makeNeedsInputResponse())
      expect(screen.getByText(/will not assume one/)).toBeInTheDocument()
    })
  })

  describe('product comparison', () => {
    it('renders a column per product', () => {
      renderCard(makeComparisonResponse())

      const table = screen.getByRole('table')
      expect(
        within(table).getByRole('columnheader', { name: 'Regular Savings' }),
      ).toBeInTheDocument()
      expect(
        within(table).getByRole('columnheader', { name: 'Senior Savings' }),
      ).toBeInTheDocument()
      expect(within(table).getByText('Rs. 5,000 per quarter')).toBeInTheDocument()
      expect(within(table).getByText('Exempt')).toBeInTheDocument()
    })

    it('writes out a null cell instead of leaving it blank', () => {
      renderCard(makeComparisonResponse())

      // Senior Savings has no stated minimum balance. A blank cell would read
      // as "no minimum".
      expect(screen.getByText('Not stated in sources')).toBeInTheDocument()
    })

    it('says a blank is never assumed to mean zero', () => {
      renderCard(makeComparisonResponse())
      expect(screen.getByText(/never assumed to mean zero/)).toBeInTheDocument()
    })

    it('renders no table when the backend returned no rows', () => {
      renderCard(makeAssistantResponse())
      expect(screen.queryByRole('table')).not.toBeInTheDocument()
    })
  })

  describe('account handoff', () => {
    it('routes to an authenticated channel without inventing contacts', () => {
      renderCard(makeHandoffResponse())

      expect(screen.getByText('Outside scope')).toBeInTheDocument()
      expect(screen.getByText('This needs an authenticated channel')).toBeInTheDocument()
      expect(screen.getByText(/never share an account number/i)).toBeInTheDocument()
      expect(screen.queryByRole('link')).not.toBeInTheDocument()
    })
  })

  describe('official links', () => {
    it('renders only absolute http(s) URLs', () => {
      renderCard(
        makeAssistantResponse({
          answer: null,
          official_urls: [
            'https://bank.example.com/fd-rates',
            // Not absolute. Must be dropped, not prefixed into a live link.
            'bank.example.com/relative',
          ],
        }),
      )

      const links = screen.getAllByRole('link')
      expect(links).toHaveLength(1)
      expect(links[0]).toHaveAttribute('href', 'https://bank.example.com/fd-rates')
      expect(links[0]).toHaveAttribute('rel', expect.stringContaining('noopener'))
    })
  })

  describe('unknown states', () => {
    it('treats an unrecognised status as a failure, never as success', () => {
      renderCard(
        makeAssistantResponse({
          status: 'something_new' as AssistantResponse['status'],
          answer: null,
        }),
      )

      expect(screen.getByText('Could not complete')).toBeInTheDocument()
      expect(screen.queryByText('Completed')).not.toBeInTheDocument()
    })
  })

  describe('notes', () => {
    // Customer-facing on purpose: an internal note is held back by
    // `LimitationsNote`, and these tests are about notes not being printed
    // twice, not about which notes are internal.
    const LIMITATION =
      'The cited documents attach conditions to this figure that the wording above does not state.'

    it('does not repeat a note the answer card already printed as a limitation', () => {
      // The backend copies `answer.limitations` into `notes` for every
      // evidence-backed workflow, so rendering both put the identical
      // sentence on screen twice — read as two separate warnings.
      renderCard(
        makeAssistantResponse({
          notes: [LIMITATION],
          answer: makeAnswer({ limitations: [LIMITATION] }),
        }),
      )

      expect(screen.getAllByText(LIMITATION)).toHaveLength(1)
      expect(screen.queryByText('Assumptions and limits')).not.toBeInTheDocument()
    })

    it('still renders notes the answer did not carry', () => {
      const assumption = 'The interest rate used is the one supplied in the request.'
      renderCard(
        makeAssistantResponse({
          notes: [LIMITATION, assumption],
          answer: makeAnswer({ limitations: [LIMITATION] }),
        }),
      )

      expect(screen.getByText('Assumptions and limits')).toBeInTheDocument()
      expect(screen.getByText(assumption)).toBeInTheDocument()
      expect(screen.getAllByText(LIMITATION)).toHaveLength(1)
    })

    it('renders every note when there is no answer at all', () => {
      // A calculator result has no answer card, so nothing has been shown yet
      // and suppressing a note here would lose the assumptions entirely.
      const assumption = 'Reducing-balance interest, compounded monthly.'
      renderCard(makeEmiResponse({ notes: [assumption], answer: null }))

      expect(screen.getByText(assumption)).toBeInTheDocument()
    })
  })

  /**
   * The workflow message is built from stored chunk text for an
   * evidence-backed answer, and crawled or uploaded Markdown keeps its syntax
   * in the chunk. A plain `<p>` printed that syntax on screen, which is how
   * `## Example Bank — Sample Schedule of Charges` reached the demo.
   */
  describe('the workflow message is rendered, not printed', () => {
    it('renders a heading without its hashes', () => {
      renderCard(
        makeAssistantResponse({
          message: '## Schedule of Charges\n\nThe annual fee is 199.',
          answer: null,
        }),
      )

      expect(screen.getByText('Schedule of Charges')).toBeInTheDocument()
      expect(document.body.textContent).not.toContain('##')
    })

    it('renders inline emphasis without its asterisks', () => {
      renderCard(
        makeAssistantResponse({ message: '**Important:** the fee is 199.', answer: null }),
      )

      expect(screen.getByText('Important:')).toBeInTheDocument()
      expect(document.body.textContent).not.toContain('**')
    })

    it('renders a markdown table as a table', () => {
      renderCard(
        makeAssistantResponse({
          message: '| Charge | Amount |\n| --- | --- |\n| Annual maintenance | 123 |',
          answer: null,
        }),
      )

      expect(screen.getByRole('table')).toBeInTheDocument()
      expect(screen.getByRole('cell', { name: 'Annual maintenance' })).toBeInTheDocument()
    })

    it('preserves currency, numbers and Unicode exactly', () => {
      const message = 'वार्षिक शुल्क Rs. 1,234.50 है और यह 7.25% पर आधारित है।'
      renderCard(makeAssistantResponse({ message, answer: null }))

      expect(screen.getByText(message)).toBeInTheDocument()
    })

    it('does not print the message twice when it restates the answer', () => {
      // The answer card owns the cited version; showing both would put the
      // uncited concatenation above the citations.
      const text = 'The annual fee is 199 rupees.'
      renderCard(
        makeAssistantResponse({ message: text, answer: makeAnswer({ text, claims: [] }) }),
      )

      expect(screen.getAllByText(text)).toHaveLength(1)
    })
  })
})
