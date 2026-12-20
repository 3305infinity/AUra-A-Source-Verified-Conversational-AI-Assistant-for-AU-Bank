/**
 * Telling a caveat for the reader apart from a note for whoever runs AUra.
 *
 * `answer.limitations` carries both. Two of them appear on essentially every
 * answer -- that retrieval thresholds are uncalibrated, and that some
 * citations lack `document_title` and `effective_date` -- and both name
 * internal machinery and database columns. Under a heading called
 * "Limitations", on a page where someone is trying to find out what a debit
 * card costs, they are noise that makes the real caveats harder to see.
 *
 * ## Which way this fails
 *
 * A limitation is shown unless it is recognised here. Getting the list wrong
 * therefore shows a reader something they did not need, which is recoverable.
 * The opposite rule -- hide unless recognised -- would silently swallow the
 * next caveat the server learns to send, and in a schedule of charges the
 * caveat is frequently the part that matters.
 *
 * Deliberately absent, and so still shown: the conditions-apply caveat ("read
 * the cited passage before relying on the figure"), the note that the
 * evidence is in another language, and the standing no-account-access
 * limitation. Those are for the customer.
 *
 * The same split exists in `packages/widget/src/render.ts`. They are separate
 * copies because the widget has no dependency on this app, and both are
 * pinned by their own tests.
 */

/**
 * Distinctive fragments of the server's internal messages, in each language
 * that message is translated into. Fragments rather than whole strings
 * because two of them interpolate a count or a list of field names.
 */
const DIAGNOSTIC_FRAGMENTS = [
  // STANDING_LIMITATION -- uncalibrated retrieval thresholds.
  'thresholds are uncalibrated structural',
  'सीमाएँ अंशांकित नहीं हैं',
  'thresholds calibrated nahi hain',
  // CITATION_METADATA_GAPS -- the citation itself already says what it lacks.
  'missing metadata (',
  'मेटाडेटा उपलब्ध नहीं है (',
  'metadata maujood nahi hai (',
  // Server-side counts, emitted in English only.
  'were discarded because they',
  'text shaped like instructions to an assistant',
]

export function isDiagnostic(line: string): boolean {
  const haystack = line.toLowerCase()
  return DIAGNOSTIC_FRAGMENTS.some((fragment) => haystack.includes(fragment.toLowerCase()))
}

/** Split limitations into what the reader is shown and what is held back. */
export function partitionLimitations(lines: readonly string[]): {
  shown: string[]
  diagnostic: string[]
} {
  const shown: string[] = []
  const diagnostic: string[] = []
  for (const line of lines) (isDiagnostic(line) ? diagnostic : shown).push(line)
  return { shown, diagnostic }
}
