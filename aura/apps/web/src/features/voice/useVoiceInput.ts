import { useCallback, useEffect, useRef, useState } from 'react'

import { AuraApiError } from '@/lib/api/errors'
import {
  fetchVoiceCapability,
  transcribeVoice,
  type VoiceCapability,
  type VoiceTranscript,
} from '@/lib/api/voice'

/**
 * Recording a spoken question and turning it into editable text.
 *
 * ## The rule this hook exists to enforce
 *
 * **A transcript is never submitted.** `onTranscript` hands the text to the
 * composer, where it lands in the textarea for the user to read and correct.
 * There is no code path from a finished recording to a sent question. That is
 * not caution for its own sake: `tiny` renders "do not transfer" and "now
 * transfer" identically often enough that auto-submission would eventually
 * ask the bank something the user did not say.
 *
 * ## Why capability is fetched up front
 *
 * The server knows whether an ASR provider is configured. Without asking, the
 * only way to find out is to request microphone permission, record, upload
 * and read an error — which spends the user's goodwill and a permission
 * prompt to learn something that was knowable before the button was drawn. So
 * the microphone is hidden, not disabled, when the server says no.
 *
 * ## Permission is a distinct state, not an error
 *
 * A denied microphone is a decision the user made, often in a browser dialog
 * they have since forgotten. It gets its own state and its own message,
 * because "try again" is useless advice for it — the fix is in browser
 * settings, and the message says so.
 */
export type VoiceState =
  | 'unsupported'
  | 'unavailable'
  | 'idle'
  | 'requesting'
  | 'recording'
  | 'transcribing'
  | 'denied'
  | 'error'

/** MIME types in preference order; the first the browser supports wins. */
const CANDIDATE_TYPES = [
  'audio/webm;codecs=opus',
  'audio/webm',
  'audio/ogg;codecs=opus',
  'audio/mp4',
]

function pickMimeType(): string | undefined {
  if (typeof MediaRecorder === 'undefined') return undefined
  for (const type of CANDIDATE_TYPES) {
    if (MediaRecorder.isTypeSupported?.(type)) return type
  }
  return undefined
}

function extensionFor(mimeType: string | undefined): string {
  if (!mimeType) return 'webm'
  if (mimeType.includes('ogg')) return 'ogg'
  if (mimeType.includes('mp4')) return 'mp4'
  return 'webm'
}

function recordingSupported(): boolean {
  return (
    typeof navigator !== 'undefined' &&
    typeof navigator.mediaDevices?.getUserMedia === 'function' &&
    typeof MediaRecorder !== 'undefined'
  )
}

export function useVoiceInput({
  onTranscript,
  language,
}: {
  /** Receives the draft. The composer puts it in the textarea, nothing more. */
  onTranscript: (transcript: VoiceTranscript) => void
  language?: string
}) {
  const [state, setState] = useState<VoiceState>('idle')
  const [error, setError] = useState<string | null>(null)
  const [capability, setCapability] = useState<VoiceCapability | null>(null)
  const [seconds, setSeconds] = useState(0)

  const recorderRef = useRef<MediaRecorder | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const streamRef = useRef<MediaStream | null>(null)
  const tickRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const limitRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  // Set when the user cancels, so the `stop` handler knows to discard the
  // audio instead of uploading it. Without it, pressing cancel still sends
  // the recording — the recorder fires `stop` either way.
  const discardRef = useRef(false)
  const mountedRef = useRef(true)

  const releaseStream = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop())
    streamRef.current = null
    if (tickRef.current) clearInterval(tickRef.current)
    if (limitRef.current) clearTimeout(limitRef.current)
    tickRef.current = null
    limitRef.current = null
  }, [])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      // Releasing the microphone on unmount is not tidiness: the browser's
      // recording indicator stays lit until every track is stopped, and a
      // user who navigated away would see the site apparently still
      // listening.
      if (recorderRef.current?.state === 'recording') recorderRef.current.stop()
      releaseStream()
    }
  }, [releaseStream])

  useEffect(() => {
    if (!recordingSupported()) {
      setState('unsupported')
      return
    }

    let cancelled = false
    fetchVoiceCapability()
      .then((result) => {
        if (cancelled || !mountedRef.current) return
        setCapability(result)
        setState(result.available ? 'idle' : 'unavailable')
        if (!result.available) setError(result.reason)
      })
      .catch(() => {
        if (cancelled || !mountedRef.current) return
        // A failed capability check means the microphone stays hidden. The
        // conservative direction: a control that might work is worse than one
        // that is absent, because the failure would land after a permission
        // prompt.
        setState('unavailable')
      })

    return () => {
      cancelled = true
    }
  }, [])

  const upload = useCallback(
    async (blob: Blob, mimeType: string | undefined) => {
      setState('transcribing')
      try {
        const transcript = await transcribeVoice(blob, {
          language,
          filename: `recording.${extensionFor(mimeType)}`,
        })
        if (!mountedRef.current) return
        if (!transcript.text.trim()) {
          setState('error')
          setError('Nothing could be heard in that recording. Try again, closer to the mic.')
          return
        }
        setState('idle')
        setError(null)
        onTranscript(transcript)
      } catch (caught) {
        if (!mountedRef.current) return
        setState('error')
        setError(
          caught instanceof AuraApiError
            ? caught.message
            : 'The recording could not be transcribed.',
        )
      }
    },
    [language, onTranscript],
  )

  const start = useCallback(async () => {
    if (!recordingSupported()) {
      setState('unsupported')
      return
    }

    setError(null)
    setState('requesting')
    discardRef.current = false

    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (caught) {
      if (!mountedRef.current) return
      const name = caught instanceof Error ? caught.name : ''
      // NotAllowedError is a denial; SecurityError is the same thing on a
      // page the browser considers insecure. Both need settings, not a retry.
      if (name === 'NotAllowedError' || name === 'SecurityError') {
        setState('denied')
        setError(
          'Microphone access was blocked. Allow it for this site in your browser settings, then try again.',
        )
      } else if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
        setState('error')
        setError('No microphone was found.')
      } else {
        setState('error')
        setError('The microphone could not be started.')
      }
      return
    }

    if (!mountedRef.current) {
      stream.getTracks().forEach((track) => track.stop())
      return
    }

    streamRef.current = stream
    chunksRef.current = []

    const mimeType = pickMimeType()
    const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined)
    recorderRef.current = recorder

    recorder.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) chunksRef.current.push(event.data)
    }

    recorder.onstop = () => {
      releaseStream()
      const blob = new Blob(chunksRef.current, { type: mimeType ?? 'audio/webm' })
      chunksRef.current = []
      if (discardRef.current) {
        setState('idle')
        return
      }
      if (blob.size === 0) {
        setState('error')
        setError('Nothing was recorded.')
        return
      }
      void upload(blob, mimeType)
    }

    recorder.start()
    setSeconds(0)
    setState('recording')

    tickRef.current = setInterval(() => setSeconds((value) => value + 1), 1000)

    // Stop at the server's limit rather than letting the upload be rejected
    // after the fact. The user keeps the audio they recorded instead of
    // losing a long question to a 400.
    const limit = capability?.maxDurationSeconds ?? 90
    limitRef.current = setTimeout(
      () => {
        if (recorderRef.current?.state === 'recording') recorderRef.current.stop()
      },
      Math.max(1, limit) * 1000,
    )
  }, [capability, releaseStream, upload])

  const stop = useCallback(() => {
    discardRef.current = false
    if (recorderRef.current?.state === 'recording') recorderRef.current.stop()
  }, [])

  const cancel = useCallback(() => {
    discardRef.current = true
    if (recorderRef.current?.state === 'recording') {
      recorderRef.current.stop()
    } else {
      releaseStream()
      setState('idle')
    }
  }, [releaseStream])

  const dismissError = useCallback(() => {
    setError(null)
    setState((current) => (current === 'error' || current === 'denied' ? 'idle' : current))
  }, [])

  return {
    state,
    error,
    seconds,
    capability,
    /** Whether the control should be rendered at all. */
    isOffered: state !== 'unsupported' && state !== 'unavailable',
    isBusy: state === 'requesting' || state === 'recording' || state === 'transcribing',
    start,
    stop,
    cancel,
    dismissError,
  }
}
