import { AlertCircle, LogIn, RefreshCw, Timer, WifiOff } from 'lucide-react'

import { Button } from '@/components/ui/Button'
import type { AuraApiError, ApiErrorKind } from '@/lib/api/errors'

/**
 * A failed turn.
 *
 * Each failure kind gets its own treatment because the remedies differ and a
 * single "Something went wrong. Retry?" would offer the wrong action for most
 * of them:
 *
 *   - 401 -> sign in again; retrying the same request cannot help.
 *   - 403 -> nothing the user can do here.
 *   - 422 -> a frontend bug. Say so, and do not offer a retry that will fail
 *            identically. The correlation ID is what makes it reportable.
 *   - 429 -> wait, then retry.
 *   - 503 -> a provider is down; retry shortly.
 *   - timeout / network -> retry.
 *
 * The correlation ID is always shown when present. It is the only handle a
 * user has on a specific backend failure, and the backend logs it.
 */
const PRESENTATION: Record<
  ApiErrorKind,
  { title: string; icon: typeof AlertCircle; hint?: string }
> = {
  unauthenticated: {
    title: 'Your session has ended',
    icon: LogIn,
    hint: 'Sign in again to continue asking questions.',
  },
  forbidden: {
    title: 'Not permitted',
    icon: AlertCircle,
    hint: 'Your account does not have access to this.',
  },
  not_found: { title: 'Not found', icon: AlertCircle },
  validation: {
    title: 'AUra sent an invalid request',
    icon: AlertCircle,
    hint: 'This is a problem in the app, not in your question. Please report the reference below.',
  },
  rate_limited: {
    title: 'Too many questions at once',
    icon: Timer,
    hint: 'Wait a few seconds, then try again.',
  },
  unavailable: {
    title: 'Search is temporarily unavailable',
    icon: AlertCircle,
    hint: 'The retrieval service is down. Your question was not lost — try again shortly.',
  },
  server: { title: 'The service returned an error', icon: AlertCircle },
  timeout: {
    title: 'That took too long',
    icon: Timer,
    hint: 'The service did not respond in time. It may be under load.',
  },
  cancelled: { title: 'Cancelled', icon: AlertCircle },
  network: {
    title: 'Could not reach AUra',
    icon: WifiOff,
    hint: 'Check your connection, then try again.',
  },
  malformed: {
    title: 'Unreadable response',
    icon: AlertCircle,
    hint: 'The service replied in a format this version of AUra does not understand.',
  },
}

export function MessageError({
  error,
  onRetry,
  retryLabel,
}: {
  error: AuraApiError
  onRetry: () => void
  retryLabel: string
}) {
  const presentation = PRESENTATION[error.kind] ?? PRESENTATION.server
  const Icon = presentation.icon

  return (
    <div
      role="alert"
      className="rounded-lg border border-conflict/20 bg-conflict-soft p-3.5"
    >
      <div className="flex items-start gap-2.5">
        <Icon className="mt-0.5 h-4 w-4 shrink-0 text-conflict" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-conflict">{presentation.title}</p>
          <p className="mt-1 text-sm leading-6 text-ink-muted">{error.message}</p>
          {presentation.hint && (
            <p className="mt-1 text-xs leading-5 text-ink-muted">{presentation.hint}</p>
          )}

          {error.correlationId && (
            <p className="mt-2 text-[0.6875rem] text-ink-subtle">
              Reference:{' '}
              <span className="font-mono">{error.correlationId}</span>
            </p>
          )}

          {error.retryable && (
            <Button variant="secondary" size="sm" onClick={onRetry} className="mt-2.5">
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              {retryLabel}
            </Button>
          )}
        </div>
      </div>
    </div>
  )
}
