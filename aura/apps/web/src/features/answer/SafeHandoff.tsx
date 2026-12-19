import { Building2, Lock, ShieldCheck } from 'lucide-react'

/**
 * Handoff for a question AUra must not attempt.
 *
 * The backend classifies account-specific questions ("why was my card
 * declined", "what is my balance") as `out_of_scope` and returns a fixed
 * message saying it has no access to individual account details. This panel is
 * the UI half of that refusal.
 *
 * **No contact details are hard-coded.** Inventing a helpline number or a
 * branch URL in frontend source would be fabricating exactly the kind of
 * authoritative detail the rest of this interface refuses to fabricate — and a
 * wrong banking phone number is a social-engineering vector, not a cosmetic
 * bug. Real channels are rendered only when `VITE_SUPPORT_CHANNELS` supplies
 * them; otherwise the user is pointed at channels they can verify themselves.
 */
interface SupportChannel {
  label: string
  href: string
}

/** Parse `VITE_SUPPORT_CHANNELS` — a `label|url` list separated by commas. */
function configuredChannels(): SupportChannel[] {
  const raw = import.meta.env.VITE_SUPPORT_CHANNELS
  if (typeof raw !== 'string' || raw.trim() === '') return []

  return raw
    .split(',')
    .map((entry) => entry.trim())
    .filter(Boolean)
    .map((entry) => {
      const separator = entry.indexOf('|')
      if (separator === -1) return null
      const label = entry.slice(0, separator).trim()
      const href = entry.slice(separator + 1).trim()
      if (!label || !href) return null
      // Only absolute http(s) URLs. A malformed value is dropped rather than
      // rendered as a broken or, worse, misleading link.
      try {
        const url = new URL(href)
        if (url.protocol !== 'https:' && url.protocol !== 'http:') return null
      } catch {
        return null
      }
      return { label, href }
    })
    .filter((channel): channel is SupportChannel => channel !== null)
}

export function SafeHandoff({ message }: { message: string }) {
  const channels = configuredChannels()

  return (
    <section className="rounded-lg border border-brand-200 bg-brand-50 p-4">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-brand-800">
        <Lock className="h-4 w-4" aria-hidden="true" />
        This needs an authenticated channel
      </h3>

      <p className="mt-2 text-sm leading-6 text-ink-muted">{message}</p>

      <div className="mt-3 flex items-start gap-2 rounded-md bg-white/70 px-3 py-2.5">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-brand-600" aria-hidden="true" />
        <p className="text-xs leading-5 text-ink-muted">
          Never share an account number, card number, PIN or OTP here. AUra reads published
          documents only — it cannot see, verify or act on your account.
        </p>
      </div>

      {channels.length > 0 ? (
        <ul className="mt-3 flex flex-wrap gap-2">
          {channels.map((channel) => (
            <li key={channel.href}>
              <a
                href={channel.href}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 rounded-lg bg-white px-3 py-1.5 text-xs font-medium text-brand-800 ring-1 ring-inset ring-brand-200 hover:bg-brand-50"
              >
                <Building2 className="h-3.5 w-3.5" aria-hidden="true" />
                {channel.label}
              </a>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-3 text-xs leading-5 text-ink-subtle">
          Use the bank&rsquo;s official app, internet banking, a branch, or the number printed
          on the back of your card — details you can verify independently rather than ones
          quoted by an assistant.
        </p>
      )}
    </section>
  )
}
