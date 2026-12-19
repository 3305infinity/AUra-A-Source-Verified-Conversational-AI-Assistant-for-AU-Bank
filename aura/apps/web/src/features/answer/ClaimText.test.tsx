import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { ClaimText } from './ClaimText'

/**
 * Claims are quoted out of stored chunks, and crawled or uploaded Markdown
 * keeps its syntax in the chunk. The shipped build printed that syntax raw —
 * `### Debit card charges`, bare table pipes — which made a grounded answer
 * look like a rendering bug.
 *
 * The invariant underneath every test here: **presentation changes, the claim
 * does not.** The backend marks a claim `verbatim` by matching its text
 * against a cited chunk, so a component that edited the string would leave
 * that flag describing a sentence nobody wrote. Numbers, currency and
 * qualifications must all survive to the screen intact.
 */
describe('ClaimText', () => {
  describe('markdown is rendered, not printed', () => {
    it('renders a heading as text without its hashes', () => {
      render(<ClaimText text="### Debit card charges (FICTIONAL)" />)

      expect(screen.getByText('Debit card charges (FICTIONAL)')).toBeInTheDocument()
      expect(screen.queryByText(/###/)).not.toBeInTheDocument()
    })

    it('renders inline emphasis without its asterisks', () => {
      render(<ClaimText text="**Important:** the fee is 199 sample-rupees." />)

      expect(screen.getByText('Important:')).toBeInTheDocument()
      expect(document.body.textContent).toContain('the fee is 199 sample-rupees.')
      expect(document.body.textContent).not.toContain('**')
    })

    it('renders a full markdown table as a table', () => {
      render(
        <ClaimText
          text={'| Charge | Amount |\n| --- | --- |\n| Annual maintenance | 123 |'}
        />,
      )

      expect(screen.getByRole('table')).toBeInTheDocument()
      expect(screen.getByRole('cell', { name: 'Annual maintenance' })).toBeInTheDocument()
      expect(screen.getByRole('cell', { name: '123' })).toBeInTheDocument()
    })
  })

  describe('a lone table row', () => {
    // A single row is not valid GFM -- a table needs a delimiter line -- so a
    // Markdown renderer prints the pipes. This is the case the demo showed.
    it('renders as its cells, with no pipes left on screen', () => {
      render(<ClaimText text="| Annual maintenance | 123 sample-rupees |" />)

      expect(screen.getByText('Annual maintenance')).toBeInTheDocument()
      expect(screen.getByText('123 sample-rupees')).toBeInTheDocument()
      expect(document.body.textContent).not.toContain('|')
    })

    it('keeps every cell, in order', () => {
      render(<ClaimText text="| Replacement card | 77 sample-rupees | within 7 days |" />)

      const shown = document.body.textContent ?? ''
      expect(shown.indexOf('Replacement card')).toBeLessThan(shown.indexOf('77 sample-rupees'))
      expect(shown.indexOf('77 sample-rupees')).toBeLessThan(shown.indexOf('within 7 days'))
    })

    it('keeps a cell whose pipe was escaped', () => {
      render(<ClaimText text={'| Tier A \\| B | 123 |'} />)

      expect(screen.getByText('Tier A | B')).toBeInTheDocument()
    })

    it('leaves a sentence that merely contains a pipe alone', () => {
      const text = 'Charges apply to Tier A | B accounts from April.'
      render(<ClaimText text={text} />)

      expect(screen.getByText(text)).toBeInTheDocument()
    })
  })

  describe('meaning survives rendering', () => {
    it.each([
      ['currency and decimals', 'An annual fee of Rs. 1,234.50 applies.'],
      ['a percentage', 'Interest accrues at 7.25% per annum.'],
      ['a qualification', 'No fee applies, provided the balance stays above 10,000.'],
      ['Hindi text', 'वार्षिक रखरखाव शुल्क 123 रुपये प्रति वर्ष है।'],
      ['Hinglish', 'Account kholne ke liye 500 sample-rupees minimum balance chahiye.'],
    ])('preserves %s exactly', (_label, text) => {
      render(<ClaimText text={text} />)

      expect(screen.getByText(text)).toBeInTheDocument()
    })

    it('preserves a long claim in full, with no ellipsis', () => {
      const text =
        'The annual maintenance charge of 123 sample-rupees is waived for account ' +
        'holders aged 60 and above, provided the average monthly balance stays at ' +
        'or above 10,000 sample-rupees throughout the preceding financial quarter.'
      render(<ClaimText text={text} />)

      expect(screen.getByText(text)).toBeInTheDocument()
      expect(document.body.textContent).not.toContain('…')
    })

    it('does not cut a long table cell short', () => {
      const cell =
        'Annual maintenance charge for the Example Classic debit card, billed yearly'
      render(<ClaimText text={`| ${cell} | 123 sample-rupees |`} />)

      expect(screen.getByText(cell)).toBeInTheDocument()
    })
  })

  describe('the stored text stays inspectable', () => {
    // Traceability is the point of the claim list: a reader comparing against
    // the source document must be able to see precisely what was quoted,
    // pipes and all.
    it.each([
      ['prose', '**Important:** the fee is 199.'],
      ['a table row', '| Annual maintenance | 123 sample-rupees |'],
    ])('exposes the exact string as a title on %s', (_label, text) => {
      const { container } = render(<ClaimText text={text} />)

      expect(container.querySelector(`[title="${text}"]`)).not.toBeNull()
    })
  })

  describe('degenerate input', () => {
    it.each([
      ['empty', ''],
      ['whitespace', '   '],
      ['a delimiter row', '|---|---|'],
      ['a lone pipe', '|'],
    ])('renders %s without throwing', (_label, text) => {
      expect(() => render(<ClaimText text={text} />)).not.toThrow()
    })

    it('does not render a delimiter row as cells', () => {
      render(<ClaimText text="| :--- | ---: |" />)

      expect(screen.queryByText(':---')).not.toBeInTheDocument()
    })
  })
})
