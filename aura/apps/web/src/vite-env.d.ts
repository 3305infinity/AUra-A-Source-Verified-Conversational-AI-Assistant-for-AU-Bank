/// <reference types="vite/client" />

/**
 * Client-visible environment variables.
 *
 * Only `VITE_`-prefixed names are inlined into the bundle, so everything
 * declared here is public by construction. Nothing secret belongs in this
 * interface — the development auth secret is read in `vite.config.ts` under an
 * unprefixed name precisely so it cannot appear here.
 */
interface ImportMetaEnv {
  /** API origin. Defaults to the relative `/api` the dev proxy serves. */
  readonly VITE_API_BASE_URL?: string
  /** Request timeout in milliseconds. */
  readonly VITE_API_TIMEOUT_MS?: string
  /** `label|https://url` pairs, comma-separated, for the safe-handoff panel. */
  readonly VITE_SUPPORT_CHANNELS?: string
  /**
   * Clerk **publishable** key (`pk_test_…` / `pk_live_…`). Unset runs the app
   * against the development proxy instead.
   *
   * Publishable keys are designed to be public and this one is compiled into
   * the bundle. A Clerk *secret* key must never be given to this variable, or
   * to any other `VITE_` name; `features/auth/config.ts` refuses to start the
   * app if one appears here.
   */
  readonly VITE_CLERK_PUBLISHABLE_KEY?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
