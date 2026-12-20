import { describe, expect, it } from 'vitest'

import { hasDevanagari, labelContradictsScript } from './answerScript'

const ENGLISH = 'Debit Card annual charges are levied on the issuance date.'
const HINDI = 'बचत खाते पर सेवा शुल्क लागू होते हैं।'

describe('labelContradictsScript', () => {
  it('catches an answer labelled Hindi whose text is English', () => {
    // The live case: the extractive provider quotes an English schedule of
    // charges for a Hindi question and still reports `language: "hi"`.
    expect(labelContradictsScript('hi', [ENGLISH])).toBe(true)
  })

  it('says nothing about a genuinely Hindi answer', () => {
    expect(labelContradictsScript('hi', [HINDI])).toBe(false)
  })

  it('accepts a Hindi answer that quotes an English figure inside it', () => {
    // Partial Devanagari is still Hindi prose. Requiring all of it would flag
    // every correct answer that names a product or an amount in Latin script.
    expect(labelContradictsScript('hi', ['AMB INR 5000 पर शुल्क लागू होता है।'])).toBe(false)
  })

  it('never guesses about Hinglish, which is Latin script by definition', () => {
    expect(labelContradictsScript('hi-latn', [ENGLISH])).toBe(false)
    expect(labelContradictsScript('hi-latn', ['Savings account par charges lagte hain.'])).toBe(
      false,
    )
  })

  it('says nothing about an English answer', () => {
    expect(labelContradictsScript('en', [ENGLISH])).toBe(false)
  })

  it('treats empty text as no evidence either way', () => {
    expect(labelContradictsScript('hi', [])).toBe(false)
    expect(labelContradictsScript('hi', ['', '   '])).toBe(false)
  })

  it('looks across every claim, not just the first', () => {
    expect(labelContradictsScript('hi', [ENGLISH, HINDI])).toBe(false)
    expect(labelContradictsScript('hi', [ENGLISH, ENGLISH])).toBe(true)
  })

  it('handles a missing language', () => {
    expect(labelContradictsScript(null, [ENGLISH])).toBe(false)
    expect(labelContradictsScript(undefined, [ENGLISH])).toBe(false)
  })
})

describe('hasDevanagari', () => {
  it('recognises Devanagari and nothing else', () => {
    expect(hasDevanagari(HINDI)).toBe(true)
    expect(hasDevanagari(ENGLISH)).toBe(false)
    expect(hasDevanagari('12345 ₹')).toBe(false)
  })
})
