import { describe, expect, it } from 'vitest'

import { formatIndianDecimal, formatRupees } from './money'

describe('formatIndianDecimal', () => {
  it('groups the last three digits, then pairs', () => {
    expect(formatIndianDecimal('5000000')).toBe('50,00,000')
    expect(formatIndianDecimal('107469.50')).toBe('1,07,469.50')
    expect(formatIndianDecimal('1234567890')).toBe('1,23,45,67,890')
  })

  it('leaves short numbers alone', () => {
    expect(formatIndianDecimal('0')).toBe('0')
    expect(formatIndianDecimal('199')).toBe('199')
    expect(formatIndianDecimal('199.00')).toBe('199.00')
  })

  it('starts grouping at four digits', () => {
    expect(formatIndianDecimal('1000')).toBe('1,000')
    expect(formatIndianDecimal('99999')).toBe('99,999')
    expect(formatIndianDecimal('100000')).toBe('1,00,000')
  })

  it('keeps trailing zeros exactly as sent', () => {
    // The API sends "10746.95" and "10746.50"; a formatter that normalised
    // the second to "10746.5" would be editing money.
    expect(formatIndianDecimal('10746.50')).toBe('10,746.50')
    expect(formatIndianDecimal('10746.9500')).toBe('10,746.9500')
  })

  it('handles a negative sign', () => {
    expect(formatIndianDecimal('-5000000')).toBe('-50,00,000')
  })

  it('never loses precision past what a float could hold', () => {
    // 2^53 is 9007199254740992. Anything built on `Number` rounds here; this
    // is a string operation, so it does not. Note the grouping: three digits
    // and then *pairs*, all the way up — 9,00,71,99,25,47,40,993, not the
    // Western 9,007,199,254,740,993.
    expect(formatIndianDecimal('9007199254740993')).toBe('9,00,71,99,25,47,40,993')
    expect(formatIndianDecimal('0.12345678901234567890')).toBe('0.12345678901234567890')
  })

  it('returns anything it cannot parse untouched', () => {
    // A value this cannot read is a value it has no business rewriting.
    for (const odd of ['', 'N/A', '1e5', '1,000', 'Rs 500', '١٢٣', '12.']) {
      expect(formatIndianDecimal(odd)).toBe(odd)
    }
  })
})

describe('formatRupees', () => {
  it('prefixes a parsed figure', () => {
    expect(formatRupees('5000000')).toBe('₹50,00,000')
    expect(formatRupees('199')).toBe('₹199')
  })

  it('does not stamp a currency on something it could not parse', () => {
    // A source that wrote "approximately 199" may not have meant rupees, and
    // asserting otherwise would be the app adding a fact.
    expect(formatRupees('approximately 199')).toBe('approximately 199')
    expect(formatRupees('N/A')).toBe('N/A')
  })
})
