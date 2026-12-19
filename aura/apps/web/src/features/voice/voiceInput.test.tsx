import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { Composer } from '@/features/chat/Composer'
import { configureApiClient } from '@/lib/api/client'
import { stringsFor } from '@/lib/i18n'

/**
 * The voice path, end to end through the composer.
 *
 * These tests exist for one claim that cannot be checked any other way: a
 * finished transcript lands in the textarea and **is not sent**. Everything
 * else here — the recording state, the error banner, the denied-permission
 * message — is in service of that, because each is a place where a careless
 * implementation could end up calling `onSend`.
 *
 * jsdom has no `MediaRecorder` and no `navigator.mediaDevices`, so both are
 * installed as doubles. The double records what it was asked to do and emits
 * a blob on `stop()`; it does not synthesise audio. Transcription quality is
 * measured against real audio in `tests/integration/test_voice_input.py`, not
 * here — nothing in this file says anything about what Whisper can hear.
 */

const strings = stringsFor('en')

/** Counts `track.stop()` calls, which is how the microphone is released. */
let tracksStopped = 0

/** Install the browser media APIs jsdom lacks. */
function installMediaDoubles({ denied = false }: { denied?: boolean } = {}) {
  tracksStopped = 0

  const getUserMedia = vi.fn(async () => {
    if (denied) {
      const error = new Error('Permission denied')
      error.name = 'NotAllowedError'
      throw error
    }
    return {
      getTracks: () => [
        {
          stop: () => {
            tracksStopped += 1
          },
        },
      ],
    } as unknown as MediaStream
  })

  vi.stubGlobal('navigator', Object.create(navigator, { mediaDevices: { value: { getUserMedia } } }))

  class FakeMediaRecorder {
    state = 'inactive'
    ondataavailable: ((event: { data: Blob }) => void) | null = null
    onstop: (() => void) | null = null

    start() {
      this.state = 'recording'
    }

    stop() {
      this.state = 'inactive'
      this.ondataavailable?.({ data: new Blob(['x'.repeat(2048)], { type: 'audio/webm' }) })
      this.onstop?.()
    }

    static isTypeSupported() {
      return true
    }
  }

  vi.stubGlobal('MediaRecorder', FakeMediaRecorder)
  return { getUserMedia }
}

/**
 * Answer the two voice routes.
 *
 * `capability` false hides the microphone; `transcript` is what the server
 * returns for an upload. `transcribeStatus` forces the failure branch.
 */
function mockVoiceApi({
  available = true,
  text = 'Savings account ka minimum balance kitna hai?',
  transcribeStatus = 200,
}: { available?: boolean; text?: string; transcribeStatus?: number } = {}) {
  const uploads: FormData[] = []

  const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = typeof input === 'string' ? input : String(input)

    if (url.includes('/voice/capability')) {
      return new Response(
        JSON.stringify({
          available,
          reason: available ? null : 'No approved speech-to-text provider is configured.',
          max_bytes: 8_388_608,
          max_duration_seconds: 90,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    }

    if (url.includes('/voice/transcribe')) {
      uploads.push(init?.body as FormData)
      if (transcribeStatus !== 200) {
        return new Response(
          JSON.stringify({ detail: { reason: 'too_long', message: 'That clip is too long.' } }),
          { status: transcribeStatus, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return new Response(
        JSON.stringify({
          text,
          detected_language: 'hi',
          duration_seconds: 4.2,
          provider: 'local_whisper',
          model: 'tiny',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    }

    throw new Error(`unexpected request: ${url}`)
  })

  return { fetchMock, uploads }
}

function setup() {
  const onSend = vi.fn()
  const onCancel = vi.fn()
  render(
    <Composer
      onSend={onSend}
      onCancel={onCancel}
      isSending={false}
      strings={strings}
    />,
  )
  return { onSend, onCancel }
}

/** The microphone only appears once the capability response has landed. */
function micButton() {
  return screen.findByTestId('voice-start')
}

describe('voice input', () => {
  beforeEach(() => {
    configureApiClient({
      baseUrl: '/api',
      timeoutMs: 5000,
      getToken: () => null,
      onUnauthenticated: null,
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('hides the microphone when the server has no ASR provider', async () => {
    installMediaDoubles()
    mockVoiceApi({ available: false })
    setup()

    // Wait for the capability call to settle before asserting an absence,
    // otherwise this passes for the wrong reason on the first render.
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled())
    await waitFor(() => expect(screen.queryByTestId('voice-start')).not.toBeInTheDocument())
  })

  it('puts the transcript in the textarea and does not send it', async () => {
    const user = userEvent.setup()
    installMediaDoubles()
    mockVoiceApi()
    const { onSend } = setup()

    await user.click(await micButton())
    expect(await screen.findByTestId('voice-recording')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: strings.voiceStop }))

    const textarea = await screen.findByRole('textbox')
    await waitFor(() =>
      expect(textarea).toHaveValue('Savings account ka minimum balance kitna hai?'),
    )

    // The whole point: review, not submission.
    expect(onSend).not.toHaveBeenCalled()
    expect(screen.getByText(strings.voiceReview)).toBeInTheDocument()
  })

  it('appends to a draft already typed instead of replacing it', async () => {
    const user = userEvent.setup()
    installMediaDoubles()
    mockVoiceApi({ text: 'minimum balance kitna hai?' })
    setup()

    const textarea = await screen.findByRole('textbox')
    await user.type(textarea, 'Savings account ka')

    await user.click(await micButton())
    await user.click(screen.getByRole('button', { name: strings.voiceStop }))

    await waitFor(() =>
      expect(textarea).toHaveValue('Savings account ka minimum balance kitna hai?'),
    )
  })

  it('lets the user edit the transcript before sending', async () => {
    const user = userEvent.setup()
    installMediaDoubles()
    mockVoiceApi({ text: 'What is the annual debit card fee' })
    const { onSend } = setup()

    await user.click(await micButton())
    await user.click(screen.getByRole('button', { name: strings.voiceStop }))

    const textarea = await screen.findByRole('textbox')
    await waitFor(() => expect(textarea).toHaveValue('What is the annual debit card fee'))

    await user.type(textarea, '?')
    await user.click(screen.getByRole('button', { name: strings.send }))

    expect(onSend).toHaveBeenCalledWith('What is the annual debit card fee?')
  })

  it('discards the recording when cancelled, uploading nothing', async () => {
    const user = userEvent.setup()
    installMediaDoubles()
    const { uploads } = mockVoiceApi()
    const { onSend } = setup()

    await user.click(await micButton())
    await user.click(screen.getByRole('button', { name: strings.voiceCancel }))

    await waitFor(() => expect(screen.queryByTestId('voice-recording')).not.toBeInTheDocument())
    expect(uploads).toHaveLength(0)
    expect(onSend).not.toHaveBeenCalled()
    expect(await screen.findByRole('textbox')).toHaveValue('')
    // The browser's recording indicator stays lit until the track is stopped.
    expect(tracksStopped).toBeGreaterThan(0)
  })

  it('explains a denied microphone and offers no retry of the same action', async () => {
    const user = userEvent.setup()
    installMediaDoubles({ denied: true })
    mockVoiceApi()
    setup()

    await user.click(await micButton())

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/browser settings/i)

    await user.click(screen.getByRole('button', { name: strings.voiceDismiss }))
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
  })

  it('surfaces the server message when transcription is refused', async () => {
    const user = userEvent.setup()
    installMediaDoubles()
    mockVoiceApi({ transcribeStatus: 400 })
    const { onSend } = setup()

    await user.click(await micButton())
    await user.click(screen.getByRole('button', { name: strings.voiceStop }))

    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(onSend).not.toHaveBeenCalled()
    expect(screen.getByRole('textbox')).toHaveValue('')
  })

  it('sends the clip as multipart without forcing a JSON content type', async () => {
    const user = userEvent.setup()
    installMediaDoubles()
    const { uploads, fetchMock } = mockVoiceApi()
    setup()

    await user.click(await micButton())
    await user.click(screen.getByRole('button', { name: strings.voiceStop }))

    await waitFor(() => expect(uploads).toHaveLength(1))
    expect(uploads[0]?.get('audio')).toBeInstanceOf(Blob)

    // A hard-coded `application/json` here would strip the multipart boundary
    // and the server would reject every upload.
    const call = fetchMock.mock.calls.find(([input]) =>
      String(input).includes('/voice/transcribe'),
    )
    const headers = new Headers(call?.[1]?.headers)
    expect(headers.get('Content-Type')).toBeNull()
  })
})
