import { describe, expect, it } from 'vitest'

import { makeCitation } from '@/test/factories'

import { groupCitations, viewSourceUrl } from './groupCitations'

const DOC_A = '11111111-1111-4111-8111-111111111111'
const DOC_B = '22222222-2222-4222-8222-222222222222'
const PDF = 'https://bank.example.com/charges.pdf'

describe('groupCitations', () => {
  it('collapses several chunks of the same document and page', () => {
    const groups = groupCitations([
      makeCitation({ chunk_id: 'a', document_id: DOC_A, page_number: 4 }),
      makeCitation({ chunk_id: 'b', document_id: DOC_A, page_number: 4 }),
      makeCitation({ chunk_id: 'c', document_id: DOC_A, page_number: 4 }),
    ])

    expect(groups).toHaveLength(1)
    // Nothing is lost: the evidence count is still recoverable.
    expect(groups[0]!.chunkIds).toEqual(['a', 'b', 'c'])
    expect(groups[0]!.citation.chunk_id).toBe('a')
  })

  it('keeps different pages of the same document apart', () => {
    // The case that makes over-grouping dangerous: page 4 and page 11 of a
    // schedule of charges are different claims about different things.
    const groups = groupCitations([
      makeCitation({ chunk_id: 'a', document_id: DOC_A, page_number: 4 }),
      makeCitation({ chunk_id: 'b', document_id: DOC_A, page_number: 11 }),
    ])

    expect(groups).toHaveLength(2)
    expect(groups.map((group) => group.citation.page_number)).toEqual([4, 11])
  })

  it('keeps different documents apart even on the same page number', () => {
    const groups = groupCitations([
      makeCitation({ chunk_id: 'a', document_id: DOC_A, page_number: 2 }),
      makeCitation({ chunk_id: 'b', document_id: DOC_B, page_number: 2 }),
    ])
    expect(groups).toHaveLength(2)
  })

  it('groups by URL when there is no document id', () => {
    const groups = groupCitations([
      makeCitation({ chunk_id: 'a', document_id: '', source_url: PDF, page_number: 1 }),
      makeCitation({ chunk_id: 'b', document_id: '', source_url: PDF, page_number: 1 }),
    ])
    expect(groups).toHaveLength(1)
  })

  it('never merges two citations that identify nothing', () => {
    // Two anonymous sources are not evidence that they are the same source.
    const groups = groupCitations([
      makeCitation({ chunk_id: 'a', document_id: '', source_url: null }),
      makeCitation({ chunk_id: 'b', document_id: '', source_url: null }),
    ])
    expect(groups).toHaveLength(2)
  })

  it('treats a missing page as its own page rather than as any page', () => {
    const groups = groupCitations([
      makeCitation({ chunk_id: 'a', document_id: DOC_A, page_number: null }),
      makeCitation({ chunk_id: 'b', document_id: DOC_A, page_number: 4 }),
      makeCitation({ chunk_id: 'c', document_id: DOC_A, page_number: null }),
    ])
    expect(groups).toHaveLength(2)
    expect(groups[0]!.chunkIds).toEqual(['a', 'c'])
    expect(groups[1]!.chunkIds).toEqual(['b'])
  })

  it('keeps the order the server returned', () => {
    const groups = groupCitations([
      makeCitation({ chunk_id: 'a', document_id: DOC_B, page_number: 9 }),
      makeCitation({ chunk_id: 'b', document_id: DOC_A, page_number: 1 }),
      makeCitation({ chunk_id: 'c', document_id: DOC_B, page_number: 9 }),
    ])
    expect(groups.map((group) => group.citation.chunk_id)).toEqual(['a', 'b'])
  })

  it('returns nothing for nothing', () => {
    expect(groupCitations([])).toEqual([])
  })
})

describe('viewSourceUrl', () => {
  it('opens a PDF at the cited page', () => {
    expect(viewSourceUrl(makeCitation({ source_url: PDF, page_number: 4 }))).toBe(
      `${PDF}#page=4`,
    )
  })

  it('leaves a PDF alone when no page was cited', () => {
    expect(viewSourceUrl(makeCitation({ source_url: PDF, page_number: null }))).toBe(PDF)
  })

  it('does not guess an anchor on an HTML page', () => {
    const url = 'https://bank.example.com/charges'
    expect(viewSourceUrl(makeCitation({ source_url: url, page_number: 4 }))).toBe(url)
  })

  it('does not overwrite a fragment the source already had', () => {
    const url = `${PDF}#section-3`
    expect(viewSourceUrl(makeCitation({ source_url: url, page_number: 4 }))).toBe(url)
  })

  it('has no link for a document with no URL', () => {
    expect(viewSourceUrl(makeCitation({ source_url: null }))).toBeNull()
  })

  it('refuses a URL that is not http', () => {
    expect(viewSourceUrl(makeCitation({ source_url: 'javascript:alert(1)' }))).toBeNull()
    expect(viewSourceUrl(makeCitation({ source_url: 'not a url' }))).toBeNull()
  })

  it('matches .PDF regardless of case', () => {
    const url = 'https://bank.example.com/CHARGES.PDF'
    expect(viewSourceUrl(makeCitation({ source_url: url, page_number: 2 }))).toBe(
      `${url}#page=2`,
    )
  })
})
