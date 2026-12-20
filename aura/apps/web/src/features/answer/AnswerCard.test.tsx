import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  makeAnswerResponse,
  makeAnswer,
  makeCitation,
  makeClaim,
  makeConflict,
} from '@/test/factories'

import { AnswerCard } from './AnswerCard'

describe('AnswerCard', () => {
  it('states the answer status explicitly, even on success', () => {
    render(<AnswerCard response={makeAnswerResponse()} requestedLanguage="en" />)

    // The badge is always present. Absence of a badge must never be the signal
    // that an answer is trustworthy.
    expect(screen.getByText('Answered')).toBeInTheDocument()
  })

  it('renders claims rather than the concatenated answer text', () => {
    render(
      <AnswerCard
        response={makeAnswerResponse({
          answer: makeAnswer({
            text: 'Summary sentence that should not be the headline.',
            claims: [makeClaim({ text: 'The annual debit card fee is Rs. 199.' })],
          }),
        })}
        requestedLanguage="en"
      />,
    )

    expect(screen.getByText('The annual debit card fee is Rs. 199.')).toBeInTheDocument()
    expect(
      screen.queryByText('Summary sentence that should not be the headline.'),
    ).not.toBeInTheDocument()
  })

  describe('citations', () => {
    it('shows source metadata once expanded', async () => {
      const user = userEvent.setup()
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              claims: [
                makeClaim({
                  citations: [
                    makeCitation({
                      document_title: 'Schedule of Charges 2026',
                      source_url: 'https://bank.example.com/charges.pdf',
                      section_title: '1. Savings Account',
                      page_number: 1,
                      effective_date: '2026-04-01',
                      missing_fields: [],
                    }),
                  ],
                }),
              ],
            }),
          })}
          requestedLanguage="en"
        />,
      )

      await user.click(screen.getByRole('button', { name: /1 source/i }))

      expect(screen.getByText('Schedule of Charges 2026')).toBeInTheDocument()
      expect(screen.getByText('1. Savings Account')).toBeInTheDocument()
      expect(screen.getByText('Page 1')).toBeInTheDocument()
      // `/Effective/` alone also matches the visually-hidden <dt> label.
      expect(screen.getByText(/^Effective \d/)).toBeInTheDocument()

      // The link opens the PDF at the page it was cited from. `#page=` is a
      // fragment, so it never reaches the bank's server and cannot turn a
      // working link into a 404.
      const link = screen.getByRole('link', { name: /View source/ })
      expect(link).toHaveAttribute('href', 'https://bank.example.com/charges.pdf#page=1')
      expect(link).toHaveAttribute('rel', expect.stringContaining('noopener'))
    })

    it('names missing metadata instead of leaving it blank', async () => {
      const user = userEvent.setup()
      render(<AnswerCard response={makeAnswerResponse()} requestedLanguage="en" />)

      await user.click(screen.getByRole('button', { name: /1 source/i }))

      // The default factory citation has no title, URL or effective date.
      expect(screen.getByText('Untitled document')).toBeInTheDocument()
      expect(screen.getByText(/Uploaded document — no public link/)).toBeInTheDocument()
      expect(screen.getByText('Effective date not stated')).toBeInTheDocument()
      expect(screen.getByText(/Not stated by this source/)).toBeInTheDocument()
    })

    it('names an untitled document by its filename rather than guessing', async () => {
      const user = userEvent.setup()
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              claims: [
                makeClaim({
                  citations: [
                    makeCitation({
                      document_title: null,
                      document_filename: 'e01-savings-soc-en.pdf',
                    }),
                  ],
                }),
              ],
            }),
          })}
          requestedLanguage="en"
        />,
      )

      await user.click(screen.getByRole('button', { name: /1 source/i }))

      // The filename, verbatim. Not "E01 Savings SOC EN", which would read as
      // the document's real name and be one this never saw.
      expect(screen.getByText('e01-savings-soc-en.pdf')).toBeInTheDocument()
      expect(screen.queryByText('Untitled document')).not.toBeInTheDocument()
    })

    it('never renders a link when the source has no URL', async () => {
      const user = userEvent.setup()
      render(<AnswerCard response={makeAnswerResponse()} requestedLanguage="en" />)

      await user.click(screen.getByRole('button', { name: /1 source/i }))

      expect(screen.queryByRole('link')).not.toBeInTheDocument()
    })

    it('numbers citations continuously across claims', async () => {
      const user = userEvent.setup()
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              claims: [
                makeClaim({
                  text: 'First claim.',
                  // Two *different* pages. The factory's defaults make two
                  // citations the same document and the same (absent) page,
                  // which is now one grouped source rather than two -- and
                  // this test is about numbering across distinct sources.
                  citations: [
                    makeCitation({ chunk_id: 'a', page_number: 1 }),
                    makeCitation({ chunk_id: 'b', page_number: 2 }),
                  ],
                }),
                makeClaim({
                  text: 'Second claim.',
                  citations: [makeCitation({ chunk_id: 'c', page_number: 3 })],
                }),
              ],
            }),
          })}
          requestedLanguage="en"
        />,
      )

      // The second claim's single source must be [3], not a second [1].
      await user.click(screen.getByRole('button', { name: /2 sources/i }))
      await user.click(screen.getByRole('button', { name: /1 source/i }))

      const items = screen.getAllByRole('listitem')
      const text = items.map((item) => item.textContent ?? '').join(' ')
      expect(text).toContain('3')
    })

    it('marks a claim that arrived with no source at all', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({ claims: [makeClaim({ citations: [] })] }),
          })}
          requestedLanguage="en"
        />,
      )

      expect(screen.getByText('No source attached to this statement.')).toBeInTheDocument()
    })
  })

  describe('a quote that was cut off', () => {
    const SEVERED = 'Eligibility for an Everyday Savings account requires the applicant to'

    it('says the source continues without finishing the sentence', () => {
      // The claim spans a chunk boundary, so only this much was retrieved.
      // The indicator has to be visible and the words have to be untouched —
      // completing them would put generated text under a citation.
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              claims: [makeClaim({ text: SEVERED, continues_in_source: true })],
            }),
          })}
          requestedLanguage="en"
        />,
      )

      expect(screen.getByTestId('claim-continues')).toBeInTheDocument()
      expect(screen.getByText(SEVERED)).toBeInTheDocument()
    })

    it('shows no indicator on a complete sentence', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({ answer: makeAnswer({ claims: [makeClaim()] }) })}
          requestedLanguage="en"
        />,
      )

      expect(screen.queryByTestId('claim-continues')).not.toBeInTheDocument()
      expect(screen.queryByTestId('claim-continues-from')).not.toBeInTheDocument()
    })

    it('says the source started earlier when the opening was cut off', () => {
      // "nk waives…" is the back half of "Example Bank waives…". The marker
      // goes in front; the missing words are not supplied.
      const HEADLESS = 'nk waives the annual maintenance charge for holders aged 60.'
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              claims: [makeClaim({ text: HEADLESS, continues_from_source: true })],
            }),
          })}
          requestedLanguage="en"
        />,
      )

      expect(screen.getByTestId('claim-continues-from')).toBeInTheDocument()
      expect(screen.getByText(HEADLESS)).toBeInTheDocument()
    })

    it('marks both ends when a chunk came from the middle of a sentence', () => {
      const BOTH = 'nk waives the annual maintenance charge for holders aged'
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              claims: [
                makeClaim({
                  text: BOTH,
                  continues_from_source: true,
                  continues_in_source: true,
                }),
              ],
            }),
          })}
          requestedLanguage="en"
        />,
      )

      expect(screen.getByTestId('claim-continues-from')).toBeInTheDocument()
      expect(screen.getByTestId('claim-continues')).toBeInTheDocument()
      expect(screen.getByText(BOTH)).toBeInTheDocument()
    })
  })

  describe('partial answers', () => {
    it('lists what was not answered', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              state: 'partial',
              unanswered_aspects: ['Minimum balance for senior citizens'],
            }),
          })}
          requestedLanguage="en"
        />,
      )

      expect(screen.getByText('Partial answer')).toBeInTheDocument()
      expect(screen.getByText('Not answered from the sources')).toBeInTheDocument()
      expect(screen.getByText('Minimum balance for senior citizens')).toBeInTheDocument()
    })
  })

  describe('conflicting evidence', () => {
    it('shows both sides without resolving them', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({ state: 'conflicting_evidence', conflicts: [makeConflict()] }),
          })}
          requestedLanguage="en"
        />,
      )

      // The badge states the status; the panel heading is worded differently.
      expect(screen.getByText('Sources disagree')).toBeInTheDocument()
      expect(screen.getByText('Where the sources differ')).toBeInTheDocument()
      expect(screen.getByText('The annual debit card fee is Rs. 199.')).toBeInTheDocument()
      expect(screen.getByText('The annual debit card fee is Rs. 250.')).toBeInTheDocument()
    })

    it('refuses to imply the later effective date wins', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              state: 'conflicting_evidence',
              conflicts: [makeConflict({ date_separated: true })],
            }),
          })}
          requestedLanguage="en"
        />,
      )

      expect(screen.getByText(/does not assume the later one applies/i)).toBeInTheDocument()
    })
  })

  describe('insufficient evidence', () => {
    it('does not present the refusal as an answer', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              state: 'insufficient_evidence',
              text: 'Answer generation is disabled (AURA_ANSWER_PROVIDER=disabled).',
              claims: [],
              provider: 'disabled',
            }),
          })}
          requestedLanguage="en"
        />,
      )

      expect(screen.getByText('Not enough evidence')).toBeInTheDocument()
      expect(screen.getByText(/Nothing has been guessed/)).toBeInTheDocument()
      // No claim list, so no citation disclosure.
      expect(screen.queryByRole('button', { name: /source/i })).not.toBeInTheDocument()
    })

    it('explains the disabled provider rather than showing a blank answer', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({ state: 'insufficient_evidence', claims: [], provider: 'disabled' }),
          })}
          requestedLanguage="en"
        />,
      )

      expect(screen.getByText(/Answer composition is switched off/)).toBeInTheDocument()
    })
  })

  describe('out of scope', () => {
    it('hands off safely without inventing contact details', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              state: 'out_of_scope',
              text: 'This assistant has no access to individual account details.',
              claims: [],
            }),
          })}
          requestedLanguage="en"
        />,
      )

      expect(screen.getByText('This needs an authenticated channel')).toBeInTheDocument()
      expect(screen.getByText(/never share an account number/i)).toBeInTheDocument()
      // VITE_SUPPORT_CHANNELS is unset in tests, so no links may be rendered.
      expect(screen.queryByRole('link')).not.toBeInTheDocument()
    })
  })

  describe('verification transparency', () => {
    it('reports discarded claims', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({ rejected_claim_count: 2 }),
          })}
          requestedLanguage="en"
        />,
      )

      expect(screen.getByText(/2 proposed statements were discarded/)).toBeInTheDocument()
    })

    it('does not pass English quotations off as a Hindi answer', () => {
      // The live failure: asked in Hindi, the extractive provider quotes an
      // English schedule of charges verbatim and the response still reports
      // `language: "hi"`. Requested and received both being "hi", the ordinary
      // mismatch notice stays silent on exactly this case.
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              language: 'hi',
              text: 'Debit Card annual charges are levied on the issuance date.',
              claims: [
                makeClaim({ text: 'Debit Card annual charges are levied on the issuance date.' }),
              ],
            }),
          })}
          requestedLanguage="hi"
        />,
      )

      expect(screen.getByText(/quoted from documents published in English/)).toBeInTheDocument()
      // The quotation itself is untouched -- nothing is translated or hidden.
      expect(
        screen.getByText(/Debit Card annual charges are levied on the issuance date/),
      ).toBeInTheDocument()
    })

    it('says nothing when the Hindi answer really is in Hindi', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({
            answer: makeAnswer({
              language: 'hi',
              text: 'बचत खाते पर सेवा शुल्क लागू होते हैं।',
              claims: [makeClaim({ text: 'बचत खाते पर सेवा शुल्क लागू होते हैं।' })],
            }),
          })}
          requestedLanguage="hi"
        />,
      )

      expect(screen.queryByText(/quoted from documents published in English/)).not.toBeInTheDocument()
    })

    it('always shows backend limitations', () => {
      render(<AnswerCard response={makeAnswerResponse()} requestedLanguage="en" />)

      expect(screen.getByText('Limitations')).toBeInTheDocument()
      expect(screen.getByText(/attach conditions to this figure/)).toBeInTheDocument()
    })

    it('warns that retrieval scores are uncalibrated', async () => {
      const user = userEvent.setup()
      render(<AnswerCard response={makeAnswerResponse()} requestedLanguage="en" />)

      await user.click(screen.getByRole('button', { name: /how this was retrieved/i }))

      expect(screen.getByText(/Treat these scores as diagnostics/)).toBeInTheDocument()
    })
  })

  describe('language', () => {
    it('flags an answer that came back in another language', () => {
      render(
        <AnswerCard
          response={makeAnswerResponse({ answer: makeAnswer({ language: 'en' }) })}
          requestedLanguage="hi"
        />,
      )

      expect(screen.getByText(/quotes the source documents as they were published/)).toBeInTheDocument()
    })

    it('says nothing when the languages match', () => {
      render(<AnswerCard response={makeAnswerResponse()} requestedLanguage="en" />)

      expect(
        screen.queryByText(/quotes the source documents as they were published/),
      ).not.toBeInTheDocument()
    })
  })
})
