import { describe, expect, it } from 'vitest'

import { makeAnswer, makeAssistantResponse, makeCitation, makeClaim } from '@/test/factories'

import { collectSources, isSafeHttpUrl } from './registry'

describe('collectSources', () => {
  it('numbers distinct sources from one', () => {
    const response = makeAssistantResponse({
      answer: makeAnswer({
        claims: [
          makeClaim({ text: 'First.', citations: [makeCitation({ chunk_id: 'a' })] }),
          makeClaim({ text: 'Second.', citations: [makeCitation({ chunk_id: 'b' })] }),
        ],
      }),
    })

    expect(collectSources(response).map((entry) => [entry.index, entry.key])).toEqual([
      [1, 'a'],
      [2, 'b'],
    ])
  })

  it('counts one chunk cited by two claims as a single source', () => {
    // The inline numbering this replaced ran a cursor across claims, so the
    // same document appeared as both [1] and [2]. A panel listing it twice
    // would overstate how much evidence an answer rests on.
    const response = makeAssistantResponse({
      answer: makeAnswer({
        claims: [
          makeClaim({ text: 'First.', citations: [makeCitation({ chunk_id: 'same' })] }),
          makeClaim({ text: 'Second.', citations: [makeCitation({ chunk_id: 'same' })] }),
        ],
      }),
    })

    const sources = collectSources(response)
    expect(sources).toHaveLength(1)
    expect(sources[0]?.index).toBe(1)
    expect(sources[0]?.citedBy.map((claim) => claim.text)).toEqual(['First.', 'Second.'])
  })

  it('returns nothing for an abstention with no claims', () => {
    expect(
      collectSources(
        makeAssistantResponse({ answer: makeAnswer({ claims: [], state: 'insufficient_evidence' }) }),
      ),
    ).toEqual([])
  })

  it('returns nothing when there is no answer at all', () => {
    expect(collectSources(makeAssistantResponse({ answer: null }))).toEqual([])
    expect(collectSources(null)).toEqual([])
  })

  it('keeps the verbatim flag per citing claim', () => {
    const response = makeAssistantResponse({
      answer: makeAnswer({
        claims: [
          makeClaim({ text: 'Quoted.', verbatim: true, citations: [makeCitation({ chunk_id: 'x' })] }),
          makeClaim({
            text: 'Paraphrased.',
            verbatim: false,
            citations: [makeCitation({ chunk_id: 'x' })],
          }),
        ],
      }),
    })

    expect(collectSources(response)[0]?.citedBy).toEqual([
      { text: 'Quoted.', verbatim: true },
      { text: 'Paraphrased.', verbatim: false },
    ])
  })
})

describe('isSafeHttpUrl', () => {
  it('accepts http and https', () => {
    expect(isSafeHttpUrl('https://example.com/fees')).toBe(true)
    expect(isSafeHttpUrl('http://example.com')).toBe(true)
  })

  it('rejects script-bearing and non-web schemes', () => {
    // Source URLs come from crawled documents, which the backend treats as
    // untrusted throughout. Putting one of these in an href would make that
    // untrusted text executable in the reader's session.
    expect(isSafeHttpUrl('javascript:alert(1)')).toBe(false)
    expect(isSafeHttpUrl('data:text/html,<script>alert(1)</script>')).toBe(false)
    expect(isSafeHttpUrl('file:///etc/passwd')).toBe(false)
  })

  it('rejects absent and unparseable values', () => {
    expect(isSafeHttpUrl(null)).toBe(false)
    expect(isSafeHttpUrl('not a url')).toBe(false)
  })
})
