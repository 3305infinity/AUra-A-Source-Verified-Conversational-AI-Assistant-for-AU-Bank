import { render, screen, waitFor } from '@testing-library/react'
import { useEffect } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { configureApiClient, requestJson } from '@/lib/api/client'

import { AuthGate } from './AuthGate'
import { AuthProvider } from './AuthProvider'
import { useAuthSession } from './context'

/**
 * The publishable-key guard is the security-relevant part of this file.
 *
 * `config.ts` reads `import.meta.env` once at module load, so each case has to
 * stub the variable and re-import the module. `vi.resetModules()` is what
 * makes the re-import actually re-evaluate rather than hand back the cached
 * value from the previous case.
 */
async function loadConfig() {
  vi.resetModules()
  return import('./config')
}

describe('Clerk key handling', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
    vi.resetModules()
  })

  it('runs against the development proxy when no key is set', async () => {
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', '')

    const config = await loadConfig()

    expect(config.authMode).toBe('dev-proxy')
    expect(config.isClerkConfigured).toBe(false)
  })

  it('accepts a publishable key', async () => {
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', 'pk_test_Y2xlcmsuZXhhbXBsZS5jb20k')

    const config = await loadConfig()

    expect(config.authMode).toBe('clerk')
    expect(config.clerkPublishableKey).toBe('pk_test_Y2xlcmsuZXhhbXBsZS5jb20k')
  })

  it('refuses to start when a SECRET key is put in the public variable', async () => {
    // The failure that matters. Every VITE_* value is compiled into the
    // JavaScript anyone can read, so a secret key here is a published backend
    // credential. A blank page beats a running app that has leaked one.
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', 'sk_test_pretend_secret')

    await expect(loadConfig()).rejects.toThrow(/SECRET key/)
  })

  it('names the remedy when a secret key is found', async () => {
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', 'sk_live_pretend_secret')

    await expect(loadConfig()).rejects.toThrow(/Rotate that key/)
  })

  it('refuses a value that is neither', async () => {
    vi.stubEnv('VITE_CLERK_PUBLISHABLE_KEY', 'definitely-not-a-key')

    await expect(loadConfig()).rejects.toThrow(/not a Clerk publishable key/)
  })
})

/* -------------------------------------------------------------------------- */

function Probe() {
  const session = useAuthSession()
  return (
    <div>
      <p>app</p>
      <p data-testid="mode">{session.mode}</p>
      <p data-testid="label">{session.label}</p>
    </div>
  )
}

/** Fires one request on mount, so a 401 can be observed end to end. */
function FailingRequest() {
  useEffect(() => {
    void requestJson('/v1/conversations', { method: 'GET' }, () => null).catch(() => {})
  }, [])
  return <Probe />
}

describe('development session', () => {
  beforeEach(() => {
    configureApiClient({
      baseUrl: '/api',
      timeoutMs: 2000,
      getToken: () => null,
      onUnauthenticated: null,
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders the app without a sign-in screen', () => {
    render(
      <AuthProvider>
        <AuthGate>
          <Probe />
        </AuthGate>
      </AuthProvider>,
    )

    expect(screen.getByText('app')).toBeInTheDocument()
    expect(screen.getByTestId('mode')).toHaveTextContent('dev-proxy')
  })

  it('attaches no Authorization header', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response('null', { status: 200 }))

    render(
      <AuthProvider>
        <AuthGate>
          <FailingRequest />
        </AuthGate>
      </AuthProvider>,
    )

    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    // The dev proxy adds the backend's override headers server-side; the
    // shared secret they carry must never be in the bundle to attach here.
    const headers = new Headers(fetchMock.mock.calls[0]![1]?.headers)
    expect(headers.has('Authorization')).toBe(false)
  })

  it('explains a 401 as a misconfiguration, not an expired sign-in', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ error: { code: 'auth_required', message: 'No.' } }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    render(
      <AuthProvider>
        <AuthGate>
          <FailingRequest />
        </AuthGate>
      </AuthProvider>,
    )

    await waitFor(() =>
      expect(screen.getByText('The service rejected this request')).toBeInTheDocument(),
    )
    expect(screen.getByText(/AURA_DEV_AUTH_SECRET/)).toBeInTheDocument()
    // There is no sign-in to offer, so none is offered.
    expect(screen.queryByRole('button', { name: 'Sign in again' })).not.toBeInTheDocument()
  })

  it('keeps the app mounted underneath the notice', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ error: { code: 'auth_required', message: 'No.' } }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    render(
      <AuthProvider>
        <AuthGate>
          <FailingRequest />
        </AuthGate>
      </AuthProvider>,
    )

    await waitFor(() =>
      expect(screen.getByText('The service rejected this request')).toBeInTheDocument(),
    )
    // An expired token must not discard an answer the user is reading.
    expect(screen.getByText('app')).toBeInTheDocument()
  })
})
