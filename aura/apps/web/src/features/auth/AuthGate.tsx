/**
 * What the user sees before, and instead of, the app.
 *
 * Four states, and the distinctions between them are the point:
 *
 *   loading    the identity provider has not decided yet. Showing the app
 *              here would flash a signed-in shell at someone who is not.
 *   signed out Clerk's own sign-in UI. AUra does not collect credentials.
 *   expired    the API answered 401. The app stays mounted underneath — the
 *              user's place in a conversation is not thrown away because a
 *              token lapsed — with a blocking notice over it.
 *   signed in  the app.
 *
 * In development mode there is no sign-in to show. A 401 there means the
 * backend override is not configured, and the notice says exactly that
 * instead of inviting someone to sign in to nothing.
 */
import { SignIn } from '@clerk/react'

import { Logo } from '@/components/ui/Logo'
import { Spinner } from '@/components/ui/Spinner'
import { Button } from '@/components/ui/Button'

import { useAuthSession } from './context'

export function AuthGate({ children }: { children: React.ReactNode }) {
  const session = useAuthSession()

  if (!session.isLoaded) {
    return (
      <div
        className="flex h-dvh flex-col items-center justify-center gap-4 bg-surface-sunken"
        role="status"
        aria-live="polite"
      >
        <Logo />
        <div className="flex items-center gap-2 text-sm text-ink-muted">
          <Spinner className="h-4 w-4" />
          Checking your session…
        </div>
      </div>
    )
  }

  if (!session.isSignedIn) {
    return (
      <div className="flex h-dvh flex-col items-center justify-center gap-6 overflow-y-auto bg-surface-sunken p-6">
        <Logo />
        <p className="max-w-sm text-center text-sm text-ink-muted">
          Sign in to ask AUra about AU Bank products and to keep your
          conversations.
        </p>
        <SignIn />
      </div>
    )
  }

  return (
    <>
      {children}
      {session.sessionExpired && <SessionExpiredNotice />}
    </>
  )
}

/**
 * Covers the app rather than replacing it.
 *
 * Unmounting the conversation would discard an answer the user is in the
 * middle of reading, to no benefit: nothing underneath can be acted on while
 * this is up, because every action goes through the API that just refused.
 */
function SessionExpiredNotice() {
  const session = useAuthSession()
  const isDev = session.mode === 'dev-proxy'

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-ink/40 p-4 backdrop-blur-[2px]"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="session-expired-title"
    >
      <div className="w-full max-w-sm rounded-2xl bg-white p-5 shadow-lg">
        <h2 id="session-expired-title" className="text-base font-semibold text-ink">
          {isDev ? 'The service rejected this request' : 'Your session has ended'}
        </h2>
        <p className="mt-2 text-sm text-ink-muted">
          {isDev
            ? 'The API answered 401. In development that usually means the ' +
              'backend auth override is not configured — check ' +
              'AURA_DEV_AUTH_SECRET in apps/web/.env.local against the ' +
              'backend’s AURA_AUTH_TEST_OVERRIDE_SECRET.'
            : 'For your security, you have been signed out. Sign in again to ' +
              'carry on — your conversations are saved.'}
        </p>

        {!isDev && (
          <Button variant="primary" className="mt-4 w-full" onClick={session.signOut}>
            Sign in again
          </Button>
        )}
      </div>
    </div>
  )
}
