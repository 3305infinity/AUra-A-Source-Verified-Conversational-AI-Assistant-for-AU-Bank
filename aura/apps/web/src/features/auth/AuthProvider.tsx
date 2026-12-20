/**
 * The app's single source of "who is signed in", and the only place a token
 * provider is handed to the API client.
 *
 * ## Shape
 *
 * One context, two implementations, chosen once at module load by
 * `authMode` (see `config.ts`). The choice is a build-time constant, so the
 * component tree never swaps implementations at runtime and React's rules of
 * hooks are satisfied without any conditional hook calls.
 *
 * ## What identity means here
 *
 * Nothing in this file is evidence of anything. `label`, `isSignedIn` and the
 * rest drive presentation only. The server derives the tenant from the signed
 * token it verifies itself and ignores everything the browser claims — which
 * is why there is no user id in any request body in this app.
 *
 * ## Session expiry
 *
 * A token can lapse between any two requests. Rather than ask every caller to
 * recognise that, the client reports a 401 through `onUnauthenticated` and
 * this provider raises `sessionExpired` once, for the whole app.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ClerkProvider, useAuth, useUser } from '@clerk/react'

import { configureApiClient } from '@/lib/api/client'

import { authMode, clerkPublishableKey } from './config'
import { AuthContext, type AuthSession } from './context'

/* -------------------------------------------------------------------------- */
/* Development: no client-side session                                        */
/* -------------------------------------------------------------------------- */

function DevProxySession({ children }: { children: React.ReactNode }) {
  const [sessionExpired, setSessionExpired] = useState(false)

  useEffect(() => {
    configureApiClient({
      // Deliberately null. The dev server attaches the backend's override
      // headers; the shared secret they carry must never reach the bundle.
      getToken: () => null,
      onUnauthenticated: () => setSessionExpired(true),
    })
    return () => configureApiClient({ onUnauthenticated: null })
  }, [])

  const value = useMemo<AuthSession>(
    () => ({
      mode: 'dev-proxy',
      isLoaded: true,
      // Not a claim about a person. It means "requests may proceed"; the
      // backend decides whether they actually do.
      isSignedIn: true,
      // Names the session, not the occasion. This read "Demo mode" until the
      // word was ruled out of customer-facing UI, and "Development session"
      // before that, which read like a slip in a live walkthrough — as though
      // the wrong build were on screen. "Local session" is true in both
      // settings. The detail still says plainly that nobody signed in; the
      // honesty is in the tooltip, not in a label the audience has to decode.
      label: 'Local session',
      detail: 'Nobody is signed in. The local dev server supplies the identity, not a real sign-in.',
      sessionExpired,
      canSignOut: false,
      signOut: () => {},
    }),
    [sessionExpired],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

/* -------------------------------------------------------------------------- */
/* Production: Clerk                                                          */
/* -------------------------------------------------------------------------- */

function ClerkSession({ children }: { children: React.ReactNode }) {
  const { isLoaded, isSignedIn, getToken, signOut } = useAuth()
  const { user } = useUser()
  const [sessionExpired, setSessionExpired] = useState(false)

  // Clerk hands back a fresh `getToken` on most renders. Reading it through a
  // ref keeps the registration below a one-time effect while still calling
  // the current function — which is what makes refresh work without a reload:
  // `getToken()` returns a renewed token when the old one is near expiry, and
  // every request asks for it again.
  const getTokenRef = useRef(getToken)
  getTokenRef.current = getToken

  useEffect(() => {
    configureApiClient({
      getToken: () => getTokenRef.current(),
      onUnauthenticated: () => setSessionExpired(true),
    })
    return () => configureApiClient({ getToken: () => null, onUnauthenticated: null })
  }, [])

  // A fresh sign-in clears a stale expiry notice.
  useEffect(() => {
    if (isSignedIn) setSessionExpired(false)
  }, [isSignedIn])

  const doSignOut = useCallback(() => {
    // Drop the provider before the session goes, so an in-flight render
    // cannot attach a token that is about to be revoked.
    configureApiClient({ getToken: () => null })
    void signOut()
  }, [signOut])

  const value = useMemo<AuthSession>(
    () => ({
      mode: 'clerk',
      isLoaded,
      isSignedIn: isSignedIn === true,
      label: user?.primaryEmailAddress?.emailAddress ?? user?.username ?? 'Signed in',
      detail: user?.fullName ?? 'AU Bank customer',
      sessionExpired,
      canSignOut: true,
      signOut: doSignOut,
    }),
    [doSignOut, isLoaded, isSignedIn, sessionExpired, user],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

/* -------------------------------------------------------------------------- */

export function AuthProvider({ children }: { children: React.ReactNode }) {
  if (authMode === 'dev-proxy') {
    return <DevProxySession>{children}</DevProxySession>
  }

  return (
    <ClerkProvider publishableKey={clerkPublishableKey} afterSignOutUrl="/">
      <ClerkSession>{children}</ClerkSession>
    </ClerkProvider>
  )
}
