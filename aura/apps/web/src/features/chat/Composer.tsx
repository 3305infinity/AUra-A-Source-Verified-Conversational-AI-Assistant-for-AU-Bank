import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { AlertCircle, ArrowUp, Square } from 'lucide-react'

import { MicButton } from '@/features/voice/MicButton'
import { useVoiceInput } from '@/features/voice/useVoiceInput'
import { cn } from '@/lib/cn'
import type { Strings } from '@/lib/i18n'

/** Matches the backend's `Field(max_length=512)` on `AnswerQuery.question`. */
const MAX_QUESTION_LENGTH = 512

/**
 * The question input.
 *
 * The length cap mirrors the backend bound exactly, so an over-long question
 * is stopped here with a visible counter instead of becoming a 422 after the
 * user has waited for a round trip.
 *
 * Enter sends; Shift+Enter inserts a newline. The textarea auto-grows to a
 * ceiling and then scrolls — a composer that grows without limit pushes the
 * conversation off-screen.
 */
export function Composer({
  onSend,
  onCancel,
  isSending,
  strings,
  autoFocus = false,
}: {
  onSend: (question: string) => void
  onCancel: () => void
  isSending: boolean
  strings: Strings
  autoFocus?: boolean
}) {
  const [value, setValue] = useState('')
  const [wasDictated, setWasDictated] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  /**
   * A finished transcript goes into the textarea — and nowhere else.
   *
   * It is appended to whatever is already typed rather than replacing it, so
   * someone who began typing and then switched to speaking does not lose the
   * first half of their question. The caret is moved to the end and focus
   * returns to the textarea, because the next thing the user does is almost
   * always correct a word the model misheard.
   *
   * Nothing here calls `onSend`. That is the point of the whole feature.
   */
  const handleTranscript = useCallback((transcript: { text: string }) => {
    setValue((current) => {
      const addition = transcript.text.trim()
      if (!addition) return current
      return current.trim() ? `${current.trim()} ${addition}` : addition
    })
    setWasDictated(true)
    requestAnimationFrame(() => {
      const element = textareaRef.current
      if (!element) return
      element.focus()
      element.setSelectionRange(element.value.length, element.value.length)
    })
  }, [])

  /**
   * No `language` hint is passed.
   *
   * The interface language is a display preference, usually left at its
   * default, and forcing Whisper to decode in it is actively harmful: pinned
   * to `en` a Hindi sentence comes back as nonsense English, and `hi-latn`
   * (Hinglish) is not a language Whisper knows at all. Detection handles the
   * person who reads the UI in English and speaks the question in Hindi,
   * which is the common case here.
   */
  const voice = useVoiceInput({ onTranscript: handleTranscript })

  useEffect(() => {
    const element = textareaRef.current
    if (!element) return
    element.style.height = 'auto'
    element.style.height = `${Math.min(element.scrollHeight, 200)}px`
  }, [value])

  const trimmed = value.trim()
  const remaining = MAX_QUESTION_LENGTH - value.length
  const canSend = trimmed.length > 0 && !isSending && remaining >= 0

  function submit() {
    if (!canSend) return
    onSend(trimmed)
    setValue('')
    setWasDictated(false)
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    submit()
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <form onSubmit={handleSubmit} className="w-full">
      <div
        className={cn(
          'flex items-end gap-2 rounded-2xl border bg-white p-2 shadow-[0_1px_3px_rgba(22,19,26,0.06)] transition-colors',
          remaining < 0 ? 'border-conflict/40' : 'border-hairline focus-within:border-brand-300',
        )}
      >
        <label htmlFor="aura-composer" className="sr-only">
          {strings.composerPlaceholder}
        </label>
        <textarea
          id="aura-composer"
          ref={textareaRef}
          rows={1}
          value={value}
          autoFocus={autoFocus}
          onChange={(event) => {
            setValue(event.target.value)
            // Clearing the box clears the dictation notice with it; the hint
            // refers to text that no longer exists.
            if (!event.target.value.trim()) setWasDictated(false)
          }}
          onKeyDown={handleKeyDown}
          placeholder={strings.composerPlaceholder}
          aria-describedby={
            // Focus is moved here the moment a transcript arrives, so the
            // "check what was heard" hint has to be attached to the textarea
            // itself — a sighted user sees it below, and this is how everyone
            // else does.
            [
              remaining < 0 ? 'aura-composer-limit' : null,
              wasDictated ? 'aura-composer-voice-review' : null,
            ]
              .filter(Boolean)
              .join(' ') || undefined
          }
          aria-invalid={remaining < 0}
          className="max-h-[200px] flex-1 resize-none bg-transparent px-2 py-2 text-[0.9375rem] leading-6 text-ink outline-none placeholder:text-ink-subtle"
        />

        {/* The microphone sits before the send button so the tab order runs
            textarea -> record -> send, which matches the order the controls
            are used in. It is absent, not disabled, when the server reports
            no ASR provider. */}
        {voice.isOffered && !isSending && (
          <MicButton
            state={voice.state}
            seconds={voice.seconds}
            maxSeconds={voice.capability?.maxDurationSeconds ?? 90}
            onStart={() => {
              void voice.start()
            }}
            onStop={voice.stop}
            onCancel={voice.cancel}
            disabled={remaining < 0}
            labels={{
              start: strings.voiceStart,
              stop: strings.voiceStop,
              cancel: strings.voiceCancel,
              transcribing: strings.voiceTranscribing,
            }}
          />
        )}

        {isSending ? (
          <button
            type="button"
            onClick={onCancel}
            aria-label={strings.stop}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-surface-sunken text-ink-muted transition-colors hover:bg-brand-50 hover:text-brand-800"
          >
            <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
          </button>
        ) : (
          <button
            type="submit"
            disabled={!canSend}
            aria-label={strings.send}
            className={cn(
              'flex h-9 w-9 shrink-0 items-center justify-center rounded-xl transition-colors',
              canSend
                ? 'bg-brand-800 text-white hover:bg-brand-700'
                : 'cursor-not-allowed bg-surface-sunken text-ink-subtle',
            )}
          >
            <ArrowUp className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
      </div>

      {/* A failed or blocked recording is reported here rather than in the
          button, which has no room for a sentence and would lose the reason
          the moment the state reset. Dismissing it is explicit: the message
          for a denied microphone tells the user to change a browser setting,
          and a banner that vanished on its own would take that with it. */}
      {voice.error && (voice.state === 'error' || voice.state === 'denied') && (
        <div
          role="alert"
          className="mt-1.5 flex items-start gap-2 rounded-xl border border-conflict/30 bg-conflict/5 px-3 py-2"
        >
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-conflict" aria-hidden="true" />
          <p className="flex-1 text-[0.75rem] leading-5 text-ink">{voice.error}</p>
          <button
            type="button"
            onClick={voice.dismissError}
            className="shrink-0 rounded-lg px-1.5 py-0.5 text-[0.6875rem] font-medium text-ink-muted transition-colors hover:bg-surface-sunken hover:text-ink"
          >
            {strings.voiceDismiss}
          </button>
        </div>
      )}

      {wasDictated && (
        <p
          id="aura-composer-voice-review"
          role="status"
          className="mt-1.5 px-1 text-[0.6875rem] leading-4 text-brand-800"
        >
          {strings.voiceReview}
        </p>
      )}

      <div className="mt-1.5 flex items-center justify-between gap-3 px-1">
        <p className="text-[0.6875rem] leading-4 text-ink-subtle">
          AUra answers from published documents and cites its sources. Do not share account
          numbers, PINs or OTPs.
        </p>
        {/* The counter appears only near the limit — a permanent 512 countdown
            on an empty box is noise. */}
        {remaining <= 64 && (
          <p
            id="aura-composer-limit"
            className={cn(
              'shrink-0 text-[0.6875rem] tabular-nums',
              remaining < 0 ? 'font-medium text-conflict' : 'text-ink-subtle',
            )}
          >
            {remaining}
          </p>
        )}
      </div>
    </form>
  )
}
