import { FileSearch, Quote, ShieldCheck } from 'lucide-react'

import { Logo } from '@/components/ui/Logo'
import type { Strings } from '@/lib/i18n'

import { SUGGESTED_PROMPTS } from './prompts'

/**
 * The empty state.
 *
 * It introduces the product by stating its *constraints*, not its abilities.
 * "Cites every claim" and "cannot see your account" are the two things a user
 * needs to know before their first question, and both are promises this
 * backend actually keeps.
 */
export function WelcomeScreen({
  strings,
  onPick,
}: {
  strings: Strings
  onPick: (question: string) => void
}) {
  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col items-center px-4 py-10 text-center sm:py-16">
      <Logo className="scale-110" />

      <h1 className="mt-7 text-2xl font-semibold tracking-tight text-ink sm:text-[1.75rem]">
        {strings.welcomeTitle}
      </h1>
      <p className="mt-2.5 max-w-lg text-[0.9375rem] leading-7 text-ink-muted">
        {strings.welcomeBody}
      </p>

      <ul className="mt-6 flex flex-wrap justify-center gap-x-5 gap-y-2">
        <Assurance icon={Quote} text="Every claim cited" />
        <Assurance icon={FileSearch} text="Published documents only" />
        <Assurance icon={ShieldCheck} text="No access to your account" />
      </ul>

      <div className="mt-9 w-full">
        <p className="mb-3 text-xs font-medium uppercase tracking-wide text-ink-subtle">
          {strings.suggestedPrompts}
        </p>
        <ul className="grid gap-2 sm:grid-cols-2">
          {SUGGESTED_PROMPTS.map((prompt) => (
            <li key={prompt.text}>
              <button
                type="button"
                onClick={() => onPick(prompt.text)}
                className="group flex w-full items-center gap-2.5 rounded-xl border border-hairline bg-white px-3.5 py-3 text-left transition-colors hover:border-brand-200 hover:bg-brand-50"
              >
                <prompt.icon
                  className="h-4 w-4 shrink-0 text-accent transition-colors group-hover:text-brand-600"
                  aria-hidden="true"
                />
                <span className="text-sm leading-5 text-ink">{prompt.text}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}

function Assurance({
  icon: Icon,
  text,
}: {
  icon: typeof ShieldCheck
  text: string
}) {
  return (
    <li className="inline-flex items-center gap-1.5 text-xs text-ink-muted">
      <Icon className="h-3.5 w-3.5 text-brand-600" aria-hidden="true" />
      {text}
    </li>
  )
}
