import { Loader2, Mic, Square } from 'lucide-react'

import { cn } from '@/lib/cn'

import type { VoiceState } from './useVoiceInput'

function formatSeconds(total: number): string {
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return `${minutes}:${String(seconds).padStart(2, '0')}`
}

/**
 * The microphone control.
 *
 * One button with three jobs, because three buttons would be worse: in `idle`
 * it starts recording, in `recording` it stops and transcribes, and while
 * `transcribing` it is a disabled spinner. The label and the icon change with
 * the state, so a screen reader announces what pressing it will actually do
 * rather than a static "microphone".
 *
 * Keyboard access comes from it being an ordinary `<button>` in the form's
 * tab order — no key handlers, no `tabIndex`, nothing to get wrong. The
 * cancel affordance during recording is a second real button for the same
 * reason.
 *
 * `aria-live` on the timer is `off`. A region announcing a new value every
 * second makes a screen reader unusable; the state change itself is announced
 * through the button's label, which is the part that matters.
 */
export function MicButton({
  state,
  seconds,
  maxSeconds,
  onStart,
  onStop,
  onCancel,
  disabled = false,
  labels,
}: {
  state: VoiceState
  seconds: number
  maxSeconds: number
  onStart: () => void
  onStop: () => void
  onCancel: () => void
  disabled?: boolean
  labels: {
    start: string
    stop: string
    cancel: string
    transcribing: string
  }
}) {
  const isRecording = state === 'recording'
  const isTranscribing = state === 'transcribing'
  const isRequesting = state === 'requesting'

  if (isTranscribing) {
    return (
      <div
        className="flex h-9 shrink-0 items-center gap-1.5 rounded-xl bg-surface-sunken px-2.5 text-[0.6875rem] font-medium text-ink-muted"
        role="status"
        data-testid="voice-transcribing"
      >
        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
        {labels.transcribing}
      </div>
    )
  }

  if (isRecording) {
    return (
      <div className="flex shrink-0 items-center gap-1" data-testid="voice-recording">
        <button
          type="button"
          onClick={onCancel}
          aria-label={labels.cancel}
          className="flex h-9 items-center rounded-xl px-2 text-[0.6875rem] font-medium text-ink-muted transition-colors hover:bg-surface-sunken hover:text-ink"
        >
          {labels.cancel}
        </button>
        <button
          type="button"
          onClick={onStop}
          aria-label={labels.stop}
          className="flex h-9 items-center gap-1.5 rounded-xl bg-conflict px-2.5 text-white transition-colors hover:opacity-90"
        >
          <Square className="h-3 w-3 fill-current" aria-hidden="true" />
          <span className="text-[0.6875rem] font-medium tabular-nums">
            {formatSeconds(seconds)} / {formatSeconds(maxSeconds)}
          </span>
        </button>
      </div>
    )
  }

  return (
    <button
      type="button"
      onClick={onStart}
      disabled={disabled || isRequesting}
      aria-label={labels.start}
      data-testid="voice-start"
      className={cn(
        'flex h-9 w-9 shrink-0 items-center justify-center rounded-xl transition-colors',
        disabled || isRequesting
          ? 'cursor-not-allowed bg-surface-sunken text-ink-subtle'
          : 'bg-surface-sunken text-ink-muted hover:bg-brand-50 hover:text-brand-800',
      )}
    >
      {isRequesting ? (
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
      ) : (
        <Mic className="h-4 w-4" aria-hidden="true" />
      )}
    </button>
  )
}
