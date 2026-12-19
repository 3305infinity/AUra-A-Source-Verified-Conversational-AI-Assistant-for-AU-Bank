import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { makeAssistantResponse } from '@/test/factories'

import { FollowUpContext } from './FollowUpContext'

describe('FollowUpContext', () => {
  it('renders nothing for a question that referred to nothing', () => {
    const { container } = render(
      <FollowUpContext response={makeAssistantResponse()} />,
    )

    expect(container).toBeEmptyDOMElement()
  })

  it('names the product a pronoun was taken to mean', () => {
    // The property this protects: an answer about credit card fees in reply
    // to "what about its fees?" is only trustworthy if the reader can see
    // which product was assumed, and correct it when the guess was wrong.
    render(
      <FollowUpContext
        response={makeAssistantResponse({
          referents: ['credit card'],
          resolved_question: 'what about its fees? (referring to: credit card)',
        })}
      />,
    )

    expect(screen.getByTestId('resolved-reference')).toBeInTheDocument()
    expect(screen.getByText('credit card')).toBeInTheDocument()
  })

  it('lists both products of a comparison follow-up', () => {
    render(
      <FollowUpContext
        response={makeAssistantResponse({
          referents: ['current account', 'savings account'],
        })}
      />,
    )

    expect(
      screen.getByText(/current account and savings account/),
    ).toBeInTheDocument()
  })

  it('explains an unresolved reference as a reference problem', () => {
    // Not as a corpus problem. "The documents do not cover this" would be a
    // false explanation of a true abstention, and would send the user looking
    // for the answer somewhere else instead of rephrasing.
    render(
      <FollowUpContext
        response={makeAssistantResponse({ unresolved_reference: true })}
      />,
    )

    const banner = screen.getByTestId('unresolved-reference')
    expect(banner).toHaveTextContent(/not clear what this question referred to/i)
    expect(banner).toHaveTextContent(/naming the product/i)
  })

  it('prefers the unresolved warning when both could apply', () => {
    render(
      <FollowUpContext
        response={makeAssistantResponse({
          unresolved_reference: true,
          referents: ['credit card'],
        })}
      />,
    )

    expect(screen.getByTestId('unresolved-reference')).toBeInTheDocument()
    expect(screen.queryByTestId('resolved-reference')).not.toBeInTheDocument()
  })
})
