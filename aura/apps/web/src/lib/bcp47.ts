import type { Language } from './api/types'

/**
 * AUra's language code as a valid BCP 47 tag for an HTML `lang` attribute.
 *
 * The API reports `hi-latn`, which is the lower-cased form used throughout the
 * backend and the URL layer. BCP 47 writes a script subtag in title case —
 * `hi-Latn` — and assistive technology matches on it, so the lower-cased form
 * is not reliably recognised as "Hindi in Latin script".
 *
 * One function rather than an inline ternary in each caller: `useLanguage`
 * already does this for `<html lang>`, and a second copy that disagreed would
 * tag a Hindi caveat differently from the page around it.
 */
export function bcp47(language: Language): string {
  return language === 'hi-latn' ? 'hi-Latn' : language
}
