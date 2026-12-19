/**
 * Readable money, without ever turning it into a number.
 *
 * The API serialises `Decimal` as a JSON **string** and nothing in this app
 * parses one — an instalment has to survive storage and display unchanged,
 * and `Number('10746.95')` is where that stops being true. So the grouping
 * here is a string operation: digits are moved, never arithmetic.
 *
 * That rules out `Intl.NumberFormat`, which takes a `number` and would
 * quietly round anything past 2^53 or reformat a trailing zero away. The
 * grouping it would apply for `en-IN` is reproduced instead: three digits,
 * then twos.
 *
 *     5000000    -> 50,00,000
 *     107469.50  -> 1,07,469.50
 *
 * Anything that is not a plain decimal is returned untouched. A value this
 * cannot parse is a value it has no business rewriting.
 */

const DECIMAL = /^(-?)(\d+)(\.\d+)?$/

/** Indian digit grouping: the last three digits, then pairs. */
function group(digits: string): string {
  if (digits.length <= 3) return digits
  const tail = digits.slice(-3)
  const head = digits.slice(0, -3)
  const pairs = head.replace(/\B(?=(\d{2})+(?!\d))/g, ',')
  return `${pairs},${tail}`
}

export function formatIndianDecimal(value: string): string {
  const match = DECIMAL.exec(value.trim())
  if (!match) return value
  const [, sign, whole, fraction = ''] = match
  return `${sign}${group(whole!)}${fraction}`
}

/**
 * The same, prefixed with the rupee sign.
 *
 * Only for figures already known to be rupees. It is not applied to anything
 * quoted out of a document: a source that wrote "199" may have meant a
 * different currency, and stamping ₹ on it would be this app asserting
 * something the document did not say.
 */
export function formatRupees(value: string): string {
  const formatted = formatIndianDecimal(value)
  return formatted === value && !DECIMAL.test(value.trim())
    ? value
    : `₹${formatted}`
}
