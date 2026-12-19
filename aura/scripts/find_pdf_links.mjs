/**
 * List the PDFs that a saved page links to, by reading the page's own DOM.
 *
 * A fee page is often a wrapper: "Download PDF for all Savings Account service
 * fees and charges" sits where the numbers should be, and the numbers are in
 * the linked document. Those URLs are not in the crawl inventory because they
 * are only discoverable by opening the page, so this script opens the pages
 * that have already answered 200 and reports their `.pdf` anchors.
 *
 * It fetches nothing but the pages named on the command line, and it downloads
 * no PDFs. Same conditions as the rest of this repo's fetching: a real
 * Chromium, the repo's declared User-Agent, a minimum 8s gap, no retries.
 *
 * The first block ends the run. A 403, 429, 5xx or any Cloudflare challenge
 * marker stops everything immediately -- the point is to find out whether we
 * are welcome, not to keep asking.
 *
 *   node scripts/find_pdf_links.mjs https://www.au.bank.in/service-fee ...
 */
import { mkdir, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const playwrightModule = await import(
  pathToFileURL(
    resolve(import.meta.dirname, '..', 'packages', 'widget', 'node_modules', 'playwright', 'index.js'),
  ).href
)
const { chromium } = playwrightModule.default ?? playwrightModule

const UA = 'AUraBot/0.2 (+https://www.au.bank.in; AU Bank knowledge ingestion)'
const PACE_MS = 8000
const CHALLENGE_MARKERS = [
  'just a moment',
  'checking your browser',
  'cf-browser-verification',
  'cf_chl',
  'attention required',
  'enable javascript and cookies to continue',
]

const urls = process.argv.slice(2).filter((a) => a.startsWith('http'))
if (urls.length === 0) {
  console.error('usage: node scripts/find_pdf_links.mjs <url> [url ...]')
  process.exit(2)
}

console.log(`pages       ${urls.length}`)
console.log(`pace        ${PACE_MS / 1000}s between pages, no retries`)
console.log(`downloads   none -- this only reads anchors\n`)

const browser = await chromium.launch({ headless: true })
const context = await browser.newContext({ userAgent: UA })

const found = []
let stoppedBy = null

for (const [index, url] of urls.entries()) {
  if (index > 0) await new Promise((r) => setTimeout(r, PACE_MS))
  const page = await context.newPage()
  try {
    const response = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45000 })
    const status = response ? response.status() : 0
    const html = ((await page.content()) || '').toLowerCase()
    const challenge = CHALLENGE_MARKERS.filter((m) => html.includes(m))

    if (status === 403 || status === 429 || status >= 500) {
      stoppedBy = `HTTP ${status} on ${url}`
      break
    }
    if (challenge.length > 0) {
      stoppedBy = `challenge page on ${url} (${challenge.join(', ')})`
      break
    }
    if (status !== 200) {
      console.log(`  ${url}  HTTP ${status} -- skipped`)
      continue
    }

    // Let late-rendered link lists arrive. Same wait the PDF renderer uses.
    await page.waitForTimeout(2500)
    const anchors = await page.evaluate(() =>
      Array.from(document.querySelectorAll('a[href]'))
        .map((a) => ({ href: a.href, text: (a.textContent || '').replace(/\s+/g, ' ').trim() }))
        .filter((a) => /\.pdf(\?|#|$)/i.test(a.href)),
    )

    // Same href twice on one page is one document.
    const seen = new Set()
    for (const anchor of anchors) {
      if (seen.has(anchor.href)) continue
      seen.add(anchor.href)
      found.push({ parent_page: url, text: anchor.text, pdf: anchor.href })
    }
    console.log(`  ${url}  ${seen.size} pdf link(s)`)
  } catch (error) {
    console.log(`  ${url}  ERROR  ${error.message.split('\n')[0]}`)
  } finally {
    await page.close()
  }
}

await browser.close()

// Written out so the selection step does not need the pages fetched again.
const OUT = resolve(import.meta.dirname, '..', 'var', 'supplied', 'pdf-links.json')
await mkdir(resolve(OUT, '..'), { recursive: true })
await writeFile(OUT, JSON.stringify(found, null, 2), 'utf8')
console.log(`\n--- pdf links (${found.length}) --> ${OUT}`)

const hosts = [...new Set(found.map((r) => new URL(r.pdf).host))]
console.log(`hosts       ${hosts.join(', ') || '(none)'}`)

if (stoppedBy) {
  console.log(`\nSTOPPED on first block: ${stoppedBy}`)
  console.log('No retry was attempted and none should be.')
}
process.exit(stoppedBy ? 1 : 0)
