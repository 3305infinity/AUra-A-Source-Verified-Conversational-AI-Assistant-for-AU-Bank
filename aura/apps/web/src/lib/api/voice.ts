/**
 * Voice input: capability discovery and one-shot transcription.
 *
 * Both calls are authenticated like everything else. Neither creates or
 * stores anything — `transcribeVoice` returns a draft the user edits and then
 * submits through the ordinary message route, so there is deliberately no
 * function here that asks a question.
 */
import { requestJson, type RequestOptions } from './client'

/** `VoiceCapabilityRead`. */
export interface VoiceCapability {
  /**
   * True only when voice input is enabled, an approved ASR provider is
   * available and the media decoder is installed. The microphone control is
   * hidden when this is false rather than offered and guaranteed to fail.
   */
  available: boolean
  /** Why not, when unavailable. Names a missing capability, never a path. */
  reason: string | null
  /** Client-side limits, so an oversized clip is refused before uploading. */
  maxBytes: number
  maxDurationSeconds: number
}

/** `VoiceTranscriptRead`. */
export interface VoiceTranscript {
  /** What the model heard. Always shown for review; never auto-submitted. */
  text: string
  /** Whisper's own guess (`en`, `hi`, …). Informational only. */
  detectedLanguage: string | null
  durationSeconds: number | null
  provider: string
  model: string | null
}

function asObject(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== 'object' || value === null) {
    throw new Error(`${label} was not an object`)
  }
  return value as Record<string, unknown>
}

function decodeCapability(raw: unknown): VoiceCapability {
  const o = asObject(raw, 'capability')
  return {
    available: o.available === true,
    reason: typeof o.reason === 'string' && o.reason ? o.reason : null,
    // Defaults match the server's own, so a malformed field degrades to a
    // sane bound rather than to NaN — which would make every comparison
    // false and silently disable the client-side size check.
    maxBytes: typeof o.max_bytes === 'number' ? o.max_bytes : 8_388_608,
    maxDurationSeconds:
      typeof o.max_duration_seconds === 'number' ? o.max_duration_seconds : 90,
  }
}

function decodeTranscript(raw: unknown): VoiceTranscript {
  const o = asObject(raw, 'transcript')
  return {
    text: typeof o.text === 'string' ? o.text : '',
    detectedLanguage:
      typeof o.detected_language === 'string' && o.detected_language
        ? o.detected_language
        : null,
    durationSeconds: typeof o.duration_seconds === 'number' ? o.duration_seconds : null,
    provider: typeof o.provider === 'string' ? o.provider : 'unknown',
    model: typeof o.model === 'string' && o.model ? o.model : null,
  }
}

/** Whether the microphone should be offered, and within what limits. */
export function fetchVoiceCapability(options?: RequestOptions): Promise<VoiceCapability> {
  return requestJson('/v1/voice/capability', { method: 'GET' }, decodeCapability, options)
}

/**
 * Transcribe one recording.
 *
 * `language` is a hint for the model, not a constraint on the output. Leaving
 * it unset lets Whisper detect, which is the right default for someone who
 * switches between Hindi and English mid-conversation.
 *
 * The timeout is generous because transcription is a synchronous model pass
 * on the server, and a short default would abort clips the server would have
 * returned successfully.
 */
export function transcribeVoice(
  audio: Blob,
  { language, filename }: { language?: string; filename?: string } = {},
  options?: RequestOptions,
): Promise<VoiceTranscript> {
  const form = new FormData()
  form.append('audio', audio, filename ?? 'recording.webm')
  if (language) form.append('language', language)

  return requestJson(
    '/v1/voice/transcribe',
    { method: 'POST', body: form },
    decodeTranscript,
    { timeoutMs: 90_000, ...options },
  )
}
