/**
 * Client-side identifiers.
 *
 * Used for two things only: React keys for optimistic messages that have not
 * been stored yet, and idempotency keys. Neither is an identity claim — the
 * server never treats a client-generated id as evidence of anything, and the
 * ids it returns replace these as soon as a turn is persisted.
 */

/** `crypto.randomUUID` is unavailable on insecure non-localhost origins. */
export function newId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `id-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}
