/**
 * The auth context itself, split out from the provider that fills it.
 *
 * Two reasons it lives alone: a module that exports both components and hooks
 * breaks Fast Refresh, and every consumer imports the hook without needing to
 * pull in Clerk.
 *
 * Nothing here is evidence of anything. These fields drive presentation only —
 * the server derives the tenant from the token it verifies itself and ignores
 * whatever the browser believes about who it is.
 */
import { createContext, useContext } from 'react'

import type { AuthMode } from './config'

export interface AuthSession {
  mode: AuthMode
  /** False while the identity provider is still deciding. */
  isLoaded: boolean
  isSignedIn: boolean
  /** Primary line in the profile slot. */
  label: string
  /** Secondary line. In development it says what the session actually is. */
  detail: string
  /** The API answered 401 since the last successful request. */
  sessionExpired: boolean
  /** Whether to offer a sign-out control — there is none to offer in development. */
  canSignOut: boolean
  signOut: () => void
}

export const AuthContext = createContext<AuthSession | null>(null)

export function useAuthSession(): AuthSession {
  const value = useContext(AuthContext)
  if (!value) {
    throw new Error('useAuthSession must be used inside <AuthProvider>')
  }
  return value
}
