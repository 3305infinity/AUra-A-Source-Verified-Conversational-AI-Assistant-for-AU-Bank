import { useCallback, useEffect, useState } from 'react'

import { bcp47 } from './bcp47'
import type { Language } from './api/types'

const STORAGE_KEY = 'aura.language.v1'
const SUPPORTED: readonly Language[] = ['en', 'hi', 'hi-latn']

function isSupported(value: unknown): value is Language {
  return typeof value === 'string' && (SUPPORTED as readonly string[]).includes(value)
}

/**
 * The selected interface language, persisted and reflected on `<html lang>`.
 *
 * The initial value is read from storage, then from the browser's own
 * preference — a `hi` browser gets Hindi without being asked. Hinglish is
 * never auto-detected: `hi-latn` is a deliberate stylistic choice, not
 * something a `navigator.language` of `hi-IN` implies.
 *
 * `<html lang>` is kept in sync because screen readers choose a voice from it;
 * leaving it as `en` would have Hindi text read with English phonetics.
 */
export function useLanguage(): [Language, (language: Language) => void] {
  const [language, setLanguage] = useState<Language>(() => {
    try {
      const stored = window.localStorage.getItem(STORAGE_KEY)
      if (isSupported(stored)) return stored
    } catch {
      // Storage unavailable; fall through to the browser preference.
    }

    const preferred = typeof navigator !== 'undefined' ? navigator.language : ''
    return preferred.toLowerCase().startsWith('hi') ? 'hi' : 'en'
  })

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, language)
    } catch {
      // Not persisting a UI preference is not worth surfacing.
    }
    document.documentElement.lang = bcp47(language)
  }, [language])

  const change = useCallback((next: Language) => {
    if (isSupported(next)) setLanguage(next)
  }, [])

  return [language, change]
}
