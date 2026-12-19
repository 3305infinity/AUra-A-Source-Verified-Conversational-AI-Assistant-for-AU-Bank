import { ExternalLink } from 'lucide-react'

import { hostnameOf } from '@/lib/format'

/**
 * Official pages and forms.
 *
 * The backend guarantees these are URLs read from a cited document's stored
 * address — never composed. This component keeps that guarantee intact by
 * rendering them verbatim and by dropping any entry that does not parse as an
 * absolute http(s) URL, rather than prefixing a scheme to make it clickable.
 * A link that looks official and goes somewhere else is the worst outcome
 * available here.
 */
export function OfficialLinks({ urls }: { urls: string[] }) {
  const safe = urls.filter((url) => {
    try {
      const parsed = new URL(url)
      return parsed.protocol === 'https:' || parsed.protocol === 'http:'
    } catch {
      // Not an absolute URL. Dropped rather than repaired.
      return false
    }
  })

  if (safe.length === 0) return null

  return (
    <section className="rounded-lg border border-hairline bg-white p-3.5">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-subtle">
        Official pages
      </h3>
      <ul className="mt-2 space-y-1.5">
        {safe.map((url) => (
          <li key={url}>
            <a
              href={url}
              target="_blank"
              rel="noopener noreferrer nofollow"
              className="inline-flex max-w-full items-center gap-1.5 text-sm font-medium text-brand-700 hover:text-brand-800 hover:underline"
            >
              <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate">{hostnameOf(url) ?? url}</span>
            </a>
            <p className="truncate pl-5 text-[0.6875rem] text-ink-subtle">{url}</p>
          </li>
        ))}
      </ul>
    </section>
  )
}
