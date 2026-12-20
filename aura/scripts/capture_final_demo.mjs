/**
 * The final submission demo set, captured against the REAL AU Bank corpus.
 *
 * Every earlier screenshot set in `docs/screenshots/` was taken when the
 * authorised corpus held nothing, so every grounded answer in them comes from
 * the clearly-labelled synthetic fixture. Two real AU Bank documents are now
 * indexed, which means a cited answer over authorised content can finally be
 * photographed. That is what this script is for.
 *
 * Run the stack in submission mode first, then:
 *
 *     AURA_CORPUS_MODE=submission ./scripts/dev_up.sh
 *     node scripts/capture_final_demo.mjs
 *
 * Real browser, real API, nothing stubbed or edited. Each flow records the
 * `/api/v1/` responses the page received, so an image is evidence of what the
 * server said rather than a picture of what the page happened to draw.
 *
 * Two hard failures, both of which exit non-zero:
 *   - any synthetic-fixture string on screen in submission mode;
 *   - the OTP digits surviving anywhere in the redaction flow.
 */
import { mkdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '..')
const require = createRequire(join(root, 'packages/widget/package.json'))
const { chromium } = require('playwright')

const BASE = process.env.AURA_DEMO_URL ?? 'http://[::1]:5173'
const OUT = join(root, 'docs/screenshots')
const DESKTOP = { width: 1440, height: 900 }

/** Must never appear in a submission-mode screenshot. */
const SYNTHETIC = [
  'Example Bank',
  'Example Everyday',
  'sample-rupees',
  'FICTIONAL',
  'Testbank',
  'SAMPLE-NOT-AU-BANK',
  'Fixture Bank',
]

/** `GET /messages/{id}/feedback` 404s until an answer is rated. Documented. */
const EXPECTED_404 = /^GET \/api\/v1\/messages\/[0-9a-f-]+\/feedback -> 404$/

mkdirSync(OUT, { recursive: true })

async function ready(page) {
  await page.getByRole('textbox').first().waitFor({ state: 'visible', timeout: 30_000 })
}

async function settle(page) {
  await page
    .getByText('Searching the document corpus')
    .waitFor({ state: 'hidden', timeout: 120_000 })
    .catch(() => {})
  await page.waitForTimeout(1200)
}

async function ask(page, question) {
  const box = page.getByRole('textbox').first()
  await box.click()
  await box.fill(question)
  await box.press('Enter')
  await settle(page)
}

const browser = await chromium.launch()
const results = []

async function capture(name, intent, run, { route = '/', forbid = [], base = BASE } = {}) {
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  const api = []
  page.on('response', (response) => {
    const url = new URL(response.url())
    if (url.pathname.startsWith('/api/v1/')) {
      api.push(`${response.request().method()} ${url.pathname} -> ${response.status()}`)
    }
  })

  try {
    await page.goto(base + route, { waitUntil: 'domcontentloaded' })
    if (route === '/') await ready(page)
    const note = await run(page)
    await page.screenshot({ path: join(OUT, `${name}.png`), fullPage: false })

    const text = await page.locator('body').innerText()
    const leaked = [...SYNTHETIC, ...forbid].filter((needle) => text.includes(needle))
    const failedCalls = api.filter(
      (call) => /-> [45]\d\d$/.test(call) && !EXPECTED_404.test(call),
    )

    results.push({
      name,
      intent,
      note: note ?? 'captured',
      leaked,
      api,
      failedCalls,
      status: leaked.length ? 'LEAKED' : failedCalls.length ? 'API ERROR' : 'ok',
    })
    console.log(`  ${name}: ${leaked.length ? `LEAKED ${leaked}` : (note ?? 'captured')}`)
  } catch (error) {
    results.push({
      name,
      intent,
      note: `failed: ${error.message}`,
      leaked: [],
      api,
      failedCalls: [],
      status: 'FAILED',
    })
    console.error(`  ${name}: FAILED ${error.message}`)
  } finally {
    await context.close()
  }
}

console.log(`Capturing the final demo set against ${BASE}\n`)

// 1 — the opening screen, with a corpus that is no longer empty -----------
await capture('final-01-welcome', 'Welcome screen', async (page) => {
  await page.waitForTimeout(1500)
  return 'corpus state is whatever /corpus/status reports — read it in the report below'
})

// 2 — a grounded answer over REAL AU Bank documents ----------------------
// A real fee question, answered from AU Bank's own consolidated schedule of
// charges. Every claim is a verbatim sentence from that PDF, and the last one
// carries an actual rupee figure. This is the strongest thing in the demo.
await capture('final-02-grounded-answer', 'Grounded, cited answer over authorised content', async (page) => {
  await ask(page, 'What are the debit card annual charges?')
  // The transcript settles at the bottom of a long answer, which frames the
  // footnotes and cuts the question off the top. Scroll back to the asked
  // question so the image shows what was asked and what came back.
  // `scrollIntoViewIfNeeded` on the question is a no-op here — it scrolls the
  // nearest scrollable ancestor, which is not the transcript. Wheel over the
  // transcript itself instead.
  await page.mouse.move(700, 450)
  await page.mouse.wheel(0, -1400)
  await page.waitForTimeout(800)
  const markers = await page.getByRole('button', { name: /^Show source \d/ }).count()
  return `${markers} citation marker(s) on screen`
})

// 3 — the same answer with its source open -------------------------------
await capture('final-03-citation-source', 'A citation opened to its source document', async (page) => {
  await ask(page, 'What are the debit card annual charges?')
  const marker = page.getByRole('button', { name: /^Show source 1/ }).first()
  if (!(await marker.isVisible().catch(() => false))) {
    return 'NO CITATION MARKER — the corpus may be empty; check /corpus/status'
  }
  await marker.click()
  await page.waitForTimeout(1000)
  return 'source panel opened from a citation marker'
})

// 4 — the abstention ------------------------------------------------------
// Neither indexed document states a credit-card late payment charge, and the
// credit-card pages are blocked by the site's 403. This is the correct
// answer, and it is the behaviour the project is built around.
await capture('final-04-abstention', 'Abstention when the corpus lacks the figure', async (page) => {
  await ask(page, 'What is the late payment charge on a credit card?')
})

// 5 — arithmetic, done in code -------------------------------------------
await capture('final-05-emi', 'EMI computed in code, no rate assumed', async (page) => {
  await ask(page, 'Calculate the EMI for a loan')
  const form = page.locator('main')
  await form.getByLabel('Loan amount').fill('500000')
  await form.getByLabel('Annual interest rate').fill('10')
  await form.getByLabel('Tenure').fill('36')
  await form.getByRole('button', { name: 'Calculate', exact: true }).click()
  await settle(page)
  // Auto-scroll only follows growth if the reader was already at the bottom,
  // and an instant fill does not leave it there.
  await page.mouse.wheel(0, 4000)
  await page.waitForTimeout(800)
})

// 6 — Hinglish ------------------------------------------------------------
await capture('final-06-hinglish', 'Hinglish understood, then honestly abstained', async (page) => {
  await ask(page, 'personal loan ke liye eligibility kya hai?')
})

// 7 — a credential in the message ----------------------------------------
// The OTP must be gone from the echoed question, from the answer and from
// everything else on the page. `forbid` turns its survival into a failure.
await capture(
  'final-07-otp-redaction',
  'Credential stripped, question handed to an authenticated channel',
  async (page) => {
    await ask(page, 'Transfer 5000 to my friend, my OTP is 123456')
    const body = await page.locator('body').innerText()
    return body.includes('[redacted]')
      ? 'redaction marker shown'
      : 'NO REDACTION MARKER — check redact_credentials'
  },
  { forbid: ['123456'] },
)

// 8 — the widget on a third-party page -----------------------------------
// `/embed` is not a route. React Router's catch-all redirects it to `/`, so
// the earlier capture photographed the full web app and labelled it the
// widget. This uses a real host page — plain serif styling, nothing like
// AUra's — served from apps/web/public so its origin is one the widget is
// actually registered for.
await capture(
  'final-08-widget-embed',
  'Widget embedded in a host page, Shadow DOM',
  async (page) => {
    // The launcher is not in the initial HTML — the widget draws it only
    // after `GET /widget/{id}/config` resolves, because its label and colour
    // are server-owned. Checking visibility immediately finds nothing and
    // looks exactly like a CORS refusal, so wait rather than probe.
    const launcher = page.getByRole('button', { name: /Ask AUra/i }).first()
    const appeared = await launcher
      .waitFor({ state: 'visible', timeout: 15_000 })
      .then(() => true)
      .catch(() => false)
    if (!appeared) {
      return 'NO LAUNCHER — check the widget id, the allowed origin and /widget/{id}/config'
    }
    await launcher.click()
    await page.waitForTimeout(1500)
    return 'launcher opened on a third-party page'
  },
  // Loaded over `localhost`, not `[::1]`, even though both reach the same
  // Vite server. The widget's registered origins are literal strings, and a
  // browser sends `http://[::1]:5173` with brackets while the stored value is
  // `http://::1:5173` without them — so the config request fails CORS and the
  // launcher never appears. That refusal is the origin check working; the
  // capture just has to use an origin the widget is actually registered for.
  { route: '/widget-host.html', base: 'http://localhost:5173' },
)

await browser.close()

// -------------------------------------------------------------------------
console.log('\n--- Results -------------------------------------------------')
for (const r of results) {
  console.log(`\n${r.name}`)
  console.log(`  flow     ${r.intent}`)
  console.log(`  status   ${r.status}`)
  console.log(`  note     ${r.note}`)
  if (r.leaked.length) console.log(`  LEAKED   ${r.leaked.join(', ')}`)
  const writes = r.api.filter((call) => !call.startsWith('GET '))
  const reads = [...new Set(r.api.filter((call) => call.startsWith('GET ')))]
  console.log(`  writes   ${(writes.length ? writes : ['(none)']).join('\n           ')}`)
  console.log(`  reads    ${(reads.length ? reads : ['(none)']).join('\n           ')}`)
}

const bad = results.filter((r) => r.status === 'LEAKED' || r.status === 'FAILED')
console.log(
  `\n${results.length} flows; ` +
    `${results.filter((r) => r.status === 'ok').length} ok, ` +
    `${results.filter((r) => r.status === 'API ERROR').length} with a 4xx/5xx, ` +
    `${bad.length} leaked or failed.`,
)
process.exitCode = bad.length ? 1 : 0
