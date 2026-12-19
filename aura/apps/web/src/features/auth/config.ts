/**
 * Which authentication the build runs with, decided once at module load.
 *
 * ## Two modes, and why the fallback is not a bypass
 *
 * `clerk`     — `VITE_CLERK_PUBLISHABLE_KEY` is set. Real sign-in; every API
 *               call carries a Clerk session token in `Authorization`.
 *
 * `dev-proxy` — the key is absent. The app sends no token and the Vite dev
 *               server attaches the backend's development override headers
 *               server-side (see `vite.config.ts`). That override needs a
 *               shared secret the browser never sees, is refused outright when
 *               the backend runs in production, and exists only because the
 *               backend disables authenticated routes when `AURA_CLERK_ISSUER`
 *               is unset. Without both halves configured the API answers 401
 *               and the UI says so — it does not fake a session.
 *
 * There is exactly one authentication system here. `dev-proxy` is not a second
 * one: it is the absence of a client-side session, with the backend's own
 * development override standing in.
 *
 * ## The publishable/secret distinction is enforced, not documented
 *
 * Vite inlines every `VITE_*` variable into the bundle, where anyone can read
 * it. A Clerk *publishable* key (`pk_test_`/`pk_live_`) is designed for that.
 * A *secret* key (`sk_`) would be a full backend credential published to the
 * world. So anything that is not recognisably publishable stops the app at
 * boot. A blank page with a console error is a far better outcome than a
 * running app that has shipped a secret.
 */
export type AuthMode = 'clerk' | 'dev-proxy'

const RAW_KEY = (import.meta.env.VITE_CLERK_PUBLISHABLE_KEY ?? '').trim()

function validate(key: string): string {
  if (!key) return ''

  if (key.startsWith('sk_') || key.startsWith('clerk_secret')) {
    throw new Error(
      'VITE_CLERK_PUBLISHABLE_KEY holds what looks like a Clerk SECRET key. ' +
        'VITE_* variables are compiled into the public JavaScript bundle. ' +
        'Rotate that key now, then set the publishable key (pk_test_… or ' +
        'pk_live_…) instead. Secret keys belong only in the backend environment.',
    )
  }
  if (!key.startsWith('pk_')) {
    throw new Error(
      'VITE_CLERK_PUBLISHABLE_KEY is set but is not a Clerk publishable key ' +
        '(expected a pk_test_… or pk_live_… value). Leave it unset to run ' +
        'against the development proxy instead.',
    )
  }
  return key
}

export const clerkPublishableKey = validate(RAW_KEY)

export const authMode: AuthMode = clerkPublishableKey ? 'clerk' : 'dev-proxy'

/** True when a real identity provider is wired in. */
export const isClerkConfigured = authMode === 'clerk'
