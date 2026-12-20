import { describe, expect, it } from 'vitest'

import { partitionLimitations } from './diagnostics'

const THRESHOLDS =
  'Evidence sufficiency thresholds are uncalibrated structural defaults and have not ' +
  'been validated against an authorised corpus.'
const METADATA =
  'Some citations are missing metadata (document_title, effective_date). Missing values ' +
  'are reported as unavailable, never inferred.'
const CONDITIONS =
  'The cited documents attach conditions to one or more of these figures — for example ' +
  'a waiver, a first-year exemption or a balance requirement — that the wording above ' +
  'does not state. Read the cited passage before relying on the figure.'

describe('partitionLimitations', () => {
  it('holds back the notes about internal machinery', () => {
    const { shown, diagnostic } = partitionLimitations([THRESHOLDS, METADATA])
    expect(shown).toEqual([])
    expect(diagnostic).toEqual([THRESHOLDS, METADATA])
  })

  it('shows a caveat the reader needs', () => {
    const { shown, diagnostic } = partitionLimitations([THRESHOLDS, CONDITIONS])
    expect(shown).toEqual([CONDITIONS])
    expect(diagnostic).toEqual([THRESHOLDS])
  })

  it('shows anything it does not recognise', () => {
    // The direction that matters. A caveat the server learns to send tomorrow
    // must reach the reader without this list being updated first.
    const unknown = 'This figure applies only to accounts opened before 2024.'
    expect(partitionLimitations([unknown])).toEqual({ shown: [unknown], diagnostic: [] })
  })

  it('recognises the internal notes in Hindi and Hinglish', () => {
    const hindi =
      'साक्ष्य की पर्याप्तता की सीमाएँ अंशांकित नहीं हैं और किसी अधिकृत दस्तावेज़ संग्रह के विरुद्ध सत्यापित नहीं की गई हैं।'
    const hinglish =
      'Evidence sufficiency ke thresholds calibrated nahi hain aur kisi authorised corpus ke against verify nahi kiye gaye hain.'
    expect(partitionLimitations([hindi]).diagnostic).toEqual([hindi])
    expect(partitionLimitations([hinglish]).diagnostic).toEqual([hinglish])
  })

  it('recognises the server-side counts', () => {
    const discarded = '2 generated statement(s) were discarded because they were not supported.'
    const injected =
      '1 retrieved passage(s) contained text shaped like instructions to an assistant.'
    expect(partitionLimitations([discarded, injected]).shown).toEqual([])
  })

  it('keeps the order of what it shows', () => {
    const { shown } = partitionLimitations([CONDITIONS, THRESHOLDS, 'Third caveat.'])
    expect(shown).toEqual([CONDITIONS, 'Third caveat.'])
  })

  it('handles an empty list', () => {
    expect(partitionLimitations([])).toEqual({ shown: [], diagnostic: [] })
  })
})
