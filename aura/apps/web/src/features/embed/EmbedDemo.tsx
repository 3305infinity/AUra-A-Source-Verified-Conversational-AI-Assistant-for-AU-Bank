import { useState } from 'react'
import { Check, Copy, Info, Landmark } from 'lucide-react'

import { Logo } from '@/components/ui/Logo'
import { WidgetChat } from '@/widget/WidgetChat'

/**
 * A fictional bank's website, with the AUra widget on it.
 *
 * ## Why the host page is invented and says so
 *
 * The point of this screen is to show the widget *in situ* — a launcher over
 * someone else's layout, opening into the same grounded chat. Dressing it up
 * as au.bank.in would be a claim that AU Bank has deployed this, which is not
 * true. "Northwind Bank" is obviously fictional, and the banner says so.
 *
 * ## What the snippet shows, and what it does not
 *
 * The integration snippet is generated from the package's real exported API
 * (`AuraWidget.init`, `packages/widget/src/index.ts`) with the real option
 * names from `AuraWidgetOptions`. In particular there is **no `theme` option**:
 * appearance is delivered by `GET /widget/{id}/config` from the tenant's
 * registration, and a host page deliberately cannot override it — that is what
 * stops a page embedding someone else's widget id from restyling the
 * assistant into something that looks like it says different things.
 *
 * So the colour control below edits the *registration* values an operator
 * would save, and previews them on this page's chrome. It does not pretend the
 * host page can set them.
 *
 * The widget mounted here is the React composition in `src/widget/`, which
 * reuses the same `ChatView` as the full app, against the same API and the
 * same session. The published vanilla package is a separate build; its asset
 * is not served from a CDN anywhere, and the snippet says that too.
 */
export function EmbedDemo({ widgetId }: { widgetId: string | null }) {
  const [accent, setAccent] = useState('#54218A')
  const [copied, setCopied] = useState(false)

  const snippet = [
    `<script type="module">`,
    `  import { AuraWidget } from '@aura-banking/widget'`,
    ``,
    `  AuraWidget.init({`,
    `    widgetId: '${widgetId ?? 'YOUR_WIDGET_ID'}',`,
    `    apiBaseUrl: '${window.location.origin}/api',`,
    `    language: 'en',`,
    `  })`,
    `</script>`,
  ].join('\n')

  const copy = () => {
    void navigator.clipboard?.writeText(snippet).then(() => {
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    })
  }

  return (
    <div className="min-h-full bg-surface-sunken">
      {/* --- the honesty banner, above everything ------------------------ */}
      <p className="bg-caution-soft px-4 py-2 text-center text-xs font-medium text-caution">
        Demonstration only. &ldquo;Northwind Bank&rdquo; is a fictional company invented for
        this page. It is not AU Bank and these are not AU Bank products.
      </p>

      {/* --- fictional host page ----------------------------------------- */}
      <header
        className="border-b border-hairline px-6 py-4 text-white"
        style={{ backgroundColor: accent }}
      >
        <div className="mx-auto flex max-w-5xl items-center gap-2.5">
          <Landmark className="h-6 w-6" aria-hidden="true" />
          <span className="text-lg font-semibold tracking-tight">Northwind Bank</span>
          <nav aria-label="Host site" className="ml-auto hidden gap-5 text-sm sm:flex">
            <span>Accounts</span>
            <span>Cards</span>
            <span>Loans</span>
            <span>Support</span>
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-6 py-10">
        <h1 className="text-3xl font-semibold tracking-tight text-ink">
          Banking that answers questions
        </h1>
        <p className="mt-2 max-w-xl text-[0.9375rem] leading-7 text-ink-muted">
          This page stands in for a customer&rsquo;s website. The assistant in the corner is
          the AUra widget, running against the same API and the same grounding rules as the
          full application.
        </p>

        <div className="mt-8 grid gap-4 sm:grid-cols-3">
          {['Savings accounts', 'Credit cards', 'Home loans'].map((card) => (
            <section key={card} className="rounded-xl border border-hairline bg-white p-5">
              <h2 className="text-sm font-semibold text-ink">{card}</h2>
              <p className="mt-1.5 text-xs leading-5 text-ink-subtle">
                Placeholder host-page content. The widget does not read this page.
              </p>
            </section>
          ))}
        </div>

        {/* --- integration panel ----------------------------------------- */}
        <section className="mt-10 rounded-xl border border-hairline bg-white p-5">
          <h2 className="text-sm font-semibold text-ink">Integration</h2>

          {widgetId ? (
            <p className="mt-1 text-xs text-ink-subtle">
              Generated from the widget registered on this server. The id is public and not a
              secret.
            </p>
          ) : (
            <p className="mt-1 text-xs text-conflict">
              No widget is registered on this server yet, so the snippet shows a placeholder
              id. Register one with <code>POST /api/v1/widgets</code> to get a real one.
            </p>
          )}

          <div className="relative mt-3">
            <pre className="overflow-x-auto rounded-lg bg-ink p-4 text-xs leading-5 text-white">
              <code>{snippet}</code>
            </pre>
            <button
              type="button"
              onClick={copy}
              className="absolute right-2 top-2 inline-flex items-center gap-1 rounded-md bg-white/10 px-2 py-1 text-xs text-white hover:bg-white/20"
            >
              {copied ? (
                <Check className="h-3 w-3" aria-hidden="true" />
              ) : (
                <Copy className="h-3 w-3" aria-hidden="true" />
              )}
              {copied ? 'Copied' : 'Copy'}
            </button>
          </div>

          <p className="mt-2 flex items-start gap-1.5 text-xs leading-5 text-ink-muted">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              The package is built locally and <strong>not published to npm</strong>, so there
              is no CDN URL to paste here. Install it from{' '}
              <code>packages/widget</code> or serve <code>dist/aura.js</code> yourself.
            </span>
          </p>

          {/* --- branding ------------------------------------------------- */}
          <div className="mt-5 border-t border-hairline pt-4">
            <label
              htmlFor="accent"
              className="block text-xs font-medium text-ink-muted"
            >
              Brand colour
            </label>
            <div className="mt-1.5 flex items-center gap-2.5">
              <input
                id="accent"
                type="color"
                value={accent}
                onChange={(event) => setAccent(event.target.value)}
                className="h-8 w-14 cursor-pointer rounded border border-hairline bg-white"
              />
              <code className="text-xs text-ink">{accent.toLowerCase()}</code>
            </div>
            <p className="mt-2 text-xs leading-5 text-ink-muted">
              This previews the host page and shows the value an operator would save as{' '}
              <code>appearance.accent_colour</code> on the widget registration. It is{' '}
              <strong>not</strong> a host-page option: the widget reads its appearance from{' '}
              <code>GET /widget/&#123;id&#125;/config</code>, so a page that embeds a widget id
              cannot restyle somebody else&rsquo;s assistant.
            </p>
          </div>
        </section>

        <footer className="mt-10 flex items-center gap-2 border-t border-hairline pt-5 text-xs text-ink-subtle">
          <Logo className="scale-75 origin-left" />
          <span className="ml-auto">Fictional host page — not a real bank.</span>
        </footer>
      </main>

      <WidgetChat />
    </div>
  )
}
