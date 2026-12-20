/**
 * The welcome screen has three states, and two of them show no questions.
 *
 * That shared silence is correct — we never invent starter questions — but it
 * hid a real defect: a *failed* corpus-status call rendered "No approved
 * source documents have been indexed yet", a claim about the corpus that the
 * screen had no basis for. On a cold API the first thing a reviewer saw was
 * the product calling its own populated knowledge base empty. These tests pin
 * the distinction so it cannot collapse back into two states.
 */
import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { stringsFor } from '@/lib/i18n'

import type { CorpusStatusState } from './useCorpusStatus'
import { WelcomeScreen } from './WelcomeScreen'

const useCorpusStatus = vi.hoisted(() => vi.fn<() => CorpusStatusState>())

vi.mock('./useCorpusStatus', () => ({ useCorpusStatus }))

const strings = stringsFor('en')

function renderWelcome(state: CorpusStatusState) {
  useCorpusStatus.mockReturnValue(state)
  render(<WelcomeScreen strings={strings} onPick={vi.fn()} />)
}

describe('WelcomeScreen', () => {
  beforeEach(() => {
    useCorpusStatus.mockReset()
  })

  it('says the corpus is empty only when the status call actually succeeded', () => {
    renderWelcome({
      status: {
        state: 'awaiting_content',
        authorisedDocuments: 0,
        authorisedChunks: 0,
        provisionalDocuments: 0,
        provisionalChunks: 0,
        lastIndexedAt: null,
        approvedDomains: [],
        suggestions: [],
      },
      loadState: 'ready',
    })

    expect(screen.getByText(strings.awaitingContentTitle)).toBeInTheDocument()
    expect(screen.queryByText(strings.statusUnavailableTitle)).not.toBeInTheDocument()
  })

  it('does not claim an empty corpus when the status call failed', () => {
    renderWelcome({ status: null, loadState: 'error' })

    expect(screen.getByText(strings.statusUnavailableTitle)).toBeInTheDocument()
    expect(screen.queryByText(strings.awaitingContentTitle)).not.toBeInTheDocument()
    // The wording of the empty-corpus body is the thing that was false, so
    // assert on the sentence and not merely on the heading.
    expect(document.body.textContent).not.toContain(
      'No approved source documents have been indexed yet',
    )
  })

  it('does not warn that a journey will abstain when the corpus is unknown', () => {
    renderWelcome({ status: null, loadState: 'error' })

    expect(screen.queryByText(strings.journeyNeedsContent)).not.toBeInTheDocument()
  })

  it('shows neither notice while the status call is still in flight', () => {
    renderWelcome({ status: null, loadState: 'loading' })

    expect(screen.queryByText(strings.awaitingContentTitle)).not.toBeInTheDocument()
    expect(screen.queryByText(strings.statusUnavailableTitle)).not.toBeInTheDocument()
  })
})
