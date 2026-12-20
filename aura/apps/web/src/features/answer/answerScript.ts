/**
 * Does the answer's text match the language it says it is in?
 *
 * ## Why this is not paranoia
 *
 * The shipped `extractive` provider quotes source documents verbatim. Asked
 * in Hindi against an English corpus it returns the English sentences it
 * found -- which is correct behaviour -- but the response still reports
 * `answer.language: "hi"`, because that is the language the answer was
 * *requested and composed for*, not a claim about the script of the text.
 *
 * `LanguageMismatchNotice` compares requested against received and so stays
 * silent: both are `hi`. The reader is then shown English prose under an
 * interface that says the answer is in Hindi, with nothing saying otherwise.
 * Verified against the live backend: asking "बचत खाते पर कौन-कौन से सर्विस चार्ज
 * लगते हैं?" returns `language: "hi"` with 0% Devanagari in the text.
 *
 * ## What is and is not detectable
 *
 * Script, and only script. Devanagari is conclusive for Hindi: text with no
 * Devanagari at all is not Hindi prose. Nothing here can tell Hinglish from
 * English, since both are written in Latin -- so for `hi-latn` and `en` this
 * reports nothing rather than guessing. A wrong "this is not Hinglish" on a
 * genuinely Hinglish answer would be the UI contradicting a correct backend.
 *
 * Nothing is translated, rewritten or hidden on the strength of this. The
 * quotes stay exactly as published; the only thing that changes is whether
 * the page claims they are Hindi.
 */
import type { Language } from '@/lib/api/types'

const DEVANAGARI = /[ऀ-ॿ]/

/** True when `text` contains at least one Devanagari letter. */
export function hasDevanagari(text: string): boolean {
  return DEVANAGARI.test(text)
}

/**
 * True when the answer is labelled Hindi but no part of its prose is written
 * in Devanagari, so calling it a Hindi answer would be untrue.
 *
 * Empty text reports false: an answer with nothing in it is not evidence of
 * anything, and an abstention carries its message elsewhere.
 */
export function labelContradictsScript(
  language: Language | null | undefined,
  texts: readonly string[],
): boolean {
  if (language !== 'hi') return false
  const joined = texts.join(' ').trim()
  if (joined === '') return false
  return !hasDevanagari(joined)
}
