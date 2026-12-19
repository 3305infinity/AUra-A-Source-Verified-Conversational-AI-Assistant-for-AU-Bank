import { Languages } from 'lucide-react'

import { cn } from '@/lib/cn'
import { LANGUAGES } from '@/lib/i18n'
import type { Language } from '@/lib/api/types'

/**
 * Interface language, passed through as `AnswerQuery.language`.
 *
 * A native `<select>` rather than a custom dropdown: it is keyboard- and
 * screen-reader-correct for free, and on mobile it gets the platform picker.
 *
 * The helper text states the actual limit rather than implying full
 * multilingual answers — what comes back depends on the corpus and provider.
 * `LanguageMismatchNotice` says so again, per answer, when they differ.
 */
export function LanguageSelector({
  value,
  onChange,
  label,
  className,
  id = 'aura-language',
}: {
  value: Language
  onChange: (language: Language) => void
  label: string
  className?: string
  /**
   * Overridden when a second selector is on screen — the welcome screen shows
   * one while the sidebar still holds its own. Two controls sharing a DOM id
   * would point both labels at whichever rendered first.
   */
  id?: string
}) {
  return (
    <div className={cn('space-y-1', className)}>
      <label
        htmlFor={id}
        className="flex items-center gap-1.5 text-xs font-medium text-ink-muted"
      >
        <Languages className="h-3.5 w-3.5" aria-hidden="true" />
        {label}
      </label>

      <select
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value as Language)}
        className="w-full cursor-pointer rounded-lg border border-hairline bg-white px-2.5 py-1.5 text-sm text-ink outline-none transition-colors hover:border-brand-200 focus:border-brand-300"
      >
        {LANGUAGES.map((language) => (
          <option key={language.value} value={language.value}>
            {language.label}
          </option>
        ))}
      </select>

      <p className="text-[0.6875rem] leading-4 text-ink-subtle">
        Changes this interface. Answers follow the source documents, which may be in another
        language.
      </p>
    </div>
  )
}
