import { Calculator, FileSearch, Inbox, Quote, Search, ShieldCheck, Wallet } from 'lucide-react'

import { Logo } from '@/components/ui/Logo'
import { Spinner } from '@/components/ui/Spinner'
import { cn } from '@/lib/cn'
import type { Language } from '@/lib/api/types'
import { LANGUAGES, type Strings } from '@/lib/i18n'

import { JOURNEYS, type Journey } from './journeys'
import { useCorpusStatus } from './useCorpusStatus'

const JOURNEY_ICONS: Record<Journey['id'], typeof Wallet> = {
  fee: Wallet,
  product: Search,
  calculate: Calculator,
}

/**
 * The empty state.
 *
 * It introduces the product by stating its *constraints*, not its abilities.
 * "Cites every claim" and "cannot see your account" are the two things a user
 * needs to know before their first question, and both are promises this
 * backend actually keeps.
 *
 * The starter questions are fetched, not written. They used to be a
 * hand-authored list, which meant they described a corpus somebody hoped
 * would exist: against the corpus that actually existed, five of the six
 * returned `insufficient_evidence`, so the first thing a new user did was
 * watch the product fail. Now the backend derives them from indexed headings
 * and verifies each one through retrieval before returning it, and this
 * component renders only what survived. When nothing survives — which is the
 * truthful state until approved documents are imported — it says so instead
 * of offering something to click.
 */
export function WelcomeScreen({
  strings,
  onPick,
  language = 'en',
  onLanguageChange,
}: {
  strings: Strings
  onPick: (question: string) => void
  language?: Language
  /** Omitted by the widget shell, which has no language control of its own. */
  onLanguageChange?: (language: Language) => void
}) {
  const { status, loadState } = useCorpusStatus()
  const suggestions = status?.suggestions ?? []

  // Three states, not two. Offering no questions is right in both of the
  // non-loading ones — we must never guess at questions — but the *sentence*
  // differs. "No approved source documents have been indexed yet" is a claim
  // about the corpus, and when the status call merely failed we do not know
  // that; saying it on a cold start was telling the user something false.
  const unavailable = loadState === 'error'
  const awaiting = loadState === 'ready' && suggestions.length === 0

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

      {/* --- language -----------------------------------------------------
          A segmented toggle rather than a second copy of the sidebar's
          `<select>`. Both controls drive the same setting, so giving this one
          the identical accessible name would leave a screen-reader user — and
          `getByLabelText` — with two different widgets called "Language" and
          no way to tell them apart. */}
      {onLanguageChange && (
        <div
          role="radiogroup"
          aria-label="Interface language"
          className="mt-6 inline-flex rounded-lg border border-hairline bg-white p-0.5"
        >
          {LANGUAGES.map((option) => {
            const active = option.value === language
            return (
              <button
                key={option.value}
                type="button"
                role="radio"
                aria-checked={active}
                onClick={() => onLanguageChange(option.value)}
                className={cn(
                  'rounded-md px-3 py-1.5 text-xs font-medium transition-colors',
                  active
                    ? 'bg-brand-700 text-white'
                    : 'text-ink-muted hover:bg-brand-50 hover:text-brand-800',
                )}
              >
                {option.label}
              </button>
            )
          })}
        </div>
      )}

      {/* --- guided journeys ---------------------------------------------
          Three buttons, three real questions. Each goes through the same
          send path the composer uses, so none of them can show a result the
          backend did not produce. */}
      <div className="mt-8 w-full">
        <p className="mb-3 text-xs font-medium uppercase tracking-wide text-ink-subtle">
          {strings.journeysLabel}
        </p>
        <ul className="grid gap-2 sm:grid-cols-3">
          {JOURNEYS.map((journey) => {
            const Icon = JOURNEY_ICONS[journey.id]
            // Said up front, not discovered as a failure: a retrieval journey
            // against an empty corpus will truthfully abstain.
            const willAbstain = journey.needsCorpus && awaiting
            return (
              <li key={journey.id}>
                <button
                  type="button"
                  onClick={() => onPick(journey.question[language])}
                  className="group flex h-full w-full flex-col items-start gap-1.5 rounded-xl border border-hairline bg-white px-3.5 py-3 text-left transition-colors hover:border-brand-300 hover:bg-brand-50"
                >
                  <span className="inline-flex items-center gap-2 text-sm font-medium text-ink">
                    <Icon
                      className="h-4 w-4 shrink-0 text-brand-600"
                      aria-hidden="true"
                    />
                    {journey.label[language]}
                  </span>
                  <span className="text-xs leading-4 text-ink-subtle">
                    {willAbstain ? strings.journeyNeedsContent : journey.hint[language]}
                  </span>
                </button>
              </li>
            )
          })}
        </ul>
      </div>

      <div className="mt-9 w-full">
        {loadState === 'loading' && (
          <div
            className="flex items-center justify-center gap-2 py-6 text-sm text-ink-subtle"
            role="status"
          >
            <Spinner />
          </div>
        )}

        {awaiting && (
          <Notice
            title={strings.awaitingContentTitle}
            body={strings.awaitingContentBody}
          />
        )}
        {unavailable && (
          <Notice
            title={strings.statusUnavailableTitle}
            body={strings.statusUnavailableBody}
          />
        )}

        {suggestions.length > 0 && (
          <>
            <p className="mb-3 text-xs font-medium uppercase tracking-wide text-ink-subtle">
              {strings.suggestionsFromCorpus}
            </p>
            <ul className="grid gap-2 sm:grid-cols-2">
              {suggestions.map((suggestion) => (
                <li key={suggestion.text}>
                  <button
                    type="button"
                    onClick={() => onPick(suggestion.text)}
                    title={suggestion.sourceTitle ?? undefined}
                    className="group flex w-full items-center gap-2.5 rounded-xl border border-hairline bg-white px-3.5 py-3 text-left transition-colors hover:border-brand-200 hover:bg-brand-50"
                  >
                    <FileSearch
                      className="h-4 w-4 shrink-0 text-accent transition-colors group-hover:text-brand-600"
                      aria-hidden="true"
                    />
                    <span className="min-w-0">
                      <span className="block truncate text-sm leading-5 text-ink">
                        {suggestion.label}
                      </span>
                      {suggestion.sourceTitle && (
                        <span className="block truncate text-xs leading-4 text-ink-subtle">
                          {suggestion.sourceTitle}
                        </span>
                      )}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  )
}

/**
 * The one panel behind both non-loading empty states.
 *
 * Each is phrased as a state of the system, not a fault of the assistant.
 * "Nothing is indexed" and "we could not reach the knowledge base" are
 * different facts, and the component must not be able to say the first when
 * only the second is known — hence the caller passes the sentence in.
 *
 * The composer stays enabled underneath either one: a question asked now gets
 * a truthful "not enough evidence", which is a more convincing demonstration
 * of the grounding rules than a disabled input.
 */
function Notice({ title, body }: { title: string; body: string }) {
  return (
    <div
      role="status"
      className="rounded-xl border border-dashed border-hairline bg-surface-sunken/60 px-5 py-6 text-left"
    >
      <p className="flex items-center gap-2 text-sm font-medium text-ink">
        <Inbox className="h-4 w-4 shrink-0 text-ink-subtle" aria-hidden="true" />
        {title}
      </p>
      <p className="mt-2 text-[0.8125rem] leading-6 text-ink-muted">{body}</p>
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
