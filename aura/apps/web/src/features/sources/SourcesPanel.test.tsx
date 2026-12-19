import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { makeAnswer, makeAssistantResponse, makeCitation, makeClaim } from '@/test/factories'

import { SourcesPanel } from './SourcesPanel'
import { collectSources } from './registry'

function sourcesFrom(...citations: Parameters<typeof makeCitation>[0][]) {
  return collectSources(
    makeAssistantResponse({
      answer: makeAnswer({
        claims: citations.map((overrides, position) =>
          makeClaim({ text: `Claim ${position + 1}.`, citations: [makeCitation(overrides)] }),
        ),
      }),
    }),
  )
}

describe('SourcesPanel', () => {
  it('invites a question when nothing has been cited yet', () => {
    render(<SourcesPanel sources={[]} selectedKey={null} onSelect={vi.fn()} />)
    expect(screen.getByText('No sources yet')).toBeInTheDocument()
  })

  it('shows the document title, link and location', () => {
    const sources = sourcesFrom({
      chunk_id: 'a',
      document_title: 'Schedule of Charges',
      source_url: 'https://example.com/charges',
      section_title: 'Debit cards',
      page_number: 4,
    })

    render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)

    expect(screen.getByText('Schedule of Charges')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Open example\.com/ })).toHaveAttribute(
      'href',
      'https://example.com/charges',
    )
    expect(screen.getByText('Debit cards')).toBeInTheDocument()
    expect(screen.getByText('4')).toBeInTheDocument()
  })

  it('says a date is unavailable rather than leaving it blank', () => {
    // The rule the whole panel exists for: a reader must be able to tell that
    // an effective date is unknown, not assume the figure above it is current.
    const sources = sourcesFrom({
      chunk_id: 'a',
      effective_date: null,
      retrieved_at: null,
    })

    render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)
    expect(screen.getAllByText('Date not available')).toHaveLength(2)
  })

  it('never links a non-http source address', () => {
    const sources = sourcesFrom({ chunk_id: 'a', source_url: 'javascript:alert(1)' })

    render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)

    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(screen.getByText('Source address is not a web link')).toBeInTheDocument()
  })

  it('marks an uploaded document as having no public link', () => {
    const sources = sourcesFrom({ chunk_id: 'a', source_url: null })

    render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)
    expect(screen.getByText('Uploaded document — no public link')).toBeInTheDocument()
  })

  it('switches between sources through the tab list', async () => {
    const user = userEvent.setup()
    const onSelect = vi.fn()
    const sources = sourcesFrom(
      { chunk_id: 'a', document_title: 'First doc' },
      { chunk_id: 'b', document_title: 'Second doc' },
    )

    render(<SourcesPanel sources={sources} selectedKey="a" onSelect={onSelect} />)

    expect(screen.getByText('First doc')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: '2' }))
    expect(onSelect).toHaveBeenCalledWith('b')
  })

  it('distinguishes a verbatim quotation from a supported statement', () => {
    const sources = collectSources(
      makeAssistantResponse({
        answer: makeAnswer({
          claims: [
            makeClaim({
              text: 'Quoted.',
              verbatim: true,
              citations: [makeCitation({ chunk_id: 'a' })],
            }),
          ],
        }),
      }),
    )

    render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)
    expect(screen.getByText('Appears word for word in this document')).toBeInTheDocument()
  })

  it('offers a close control only when one is wired up', async () => {
    const user = userEvent.setup()
    const onClose = vi.fn()
    const sources = sourcesFrom({ chunk_id: 'a' })

    const { rerender } = render(
      <SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />,
    )
    expect(screen.queryByRole('button', { name: 'Close sources' })).not.toBeInTheDocument()

    rerender(
      <SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} onClose={onClose} />,
    )
    await user.click(screen.getByRole('button', { name: 'Close sources' }))
    expect(onClose).toHaveBeenCalled()
  })

  /**
   * The demo showed "Untitled document" over a source whose every field read
   * "Not stated" or "Date not available". Most of those absences were real and
   * correctly reported. Two were not: the document had a filename nobody
   * showed, and it had an indexing date that went unshown because the field on
   * screen was the *source fetch* time, which an upload never has.
   */
  describe('metadata a document does have', () => {
    it('shows the filename when there is no title, as a filename', () => {
      const sources = sourcesFrom({
        chunk_id: 'a',
        document_title: null,
        document_filename: 'schedule-of-charges.pdf',
      })

      render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)

      expect(screen.getByText(/schedule-of-charges\.pdf/)).toBeInTheDocument()
      // The absence of a title stays visible rather than being papered over.
      expect(screen.getByText('Untitled')).toBeInTheDocument()
    })

    it('still says untitled when there is no filename either', () => {
      const sources = sourcesFrom({
        chunk_id: 'a',
        document_title: null,
        document_filename: null,
      })

      render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)
      expect(screen.getByText('Untitled document')).toBeInTheDocument()
    })

    it('prefers a real title over the filename', () => {
      const sources = sourcesFrom({
        chunk_id: 'a',
        document_title: 'Schedule of Charges',
        document_filename: 'soc-v3-final-FINAL.pdf',
      })

      render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)

      expect(screen.getByText('Schedule of Charges')).toBeInTheDocument()
      expect(screen.queryByText(/soc-v3-final/)).not.toBeInTheDocument()
    })

    it('separates when the source was fetched from when it was indexed', () => {
      // An uploaded document has the second and not the first. Showing the
      // fetch time under "Last indexed" reported it as having neither.
      const sources = sourcesFrom({
        chunk_id: 'a',
        retrieved_at: null,
        indexed_at: '2026-03-04T10:00:00Z',
      })

      render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)

      expect(screen.getByText('Not fetched from a web source')).toBeInTheDocument()
      expect(screen.queryByText('Date not available')).toBeInTheDocument()
      // The indexing date is on screen rather than reported as missing.
      expect(screen.getByText(/2026/)).toBeInTheDocument()
    })

    it('shows both dates for a crawled source', () => {
      const sources = sourcesFrom({
        chunk_id: 'a',
        retrieved_at: '2026-03-01T10:00:00Z',
        indexed_at: '2026-03-04T10:00:00Z',
        effective_date: '2026-02-01',
      })

      render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)

      expect(screen.queryByText('Date not available')).not.toBeInTheDocument()
      expect(screen.queryByText('Not fetched from a web source')).not.toBeInTheDocument()
    })
  })

  describe('link safety', () => {
    it.each([
      ['javascript', 'javascript:alert(1)'],
      ['data', 'data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg=='],
      ['vbscript', 'vbscript:msgbox(1)'],
      ['file', 'file:///etc/passwd'],
    ])('never makes a %s: URL clickable', (_scheme, url) => {
      // Source URLs come from crawled pages, which are untrusted on every
      // path. An href here would run in the reader's session.
      const sources = sourcesFrom({ chunk_id: 'a', source_url: url })

      render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)

      expect(screen.queryByRole('link')).not.toBeInTheDocument()
      expect(screen.getByText('Source address is not a web link')).toBeInTheDocument()
    })

    it('opens an http(s) source in a new tab without referrer', () => {
      const sources = sourcesFrom({ chunk_id: 'a', source_url: 'https://example.com/charges' })

      render(<SourcesPanel sources={sources} selectedKey="a" onSelect={vi.fn()} />)

      const link = screen.getByRole('link')
      expect(link).toHaveAttribute('target', '_blank')
      expect(link).toHaveAttribute('rel', expect.stringContaining('noopener'))
    })
  })
})
