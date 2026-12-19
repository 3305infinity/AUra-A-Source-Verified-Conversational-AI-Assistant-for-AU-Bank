/**
 * Save the priority pages of docs/PAGES_TO_SAVE.md as PDFs, honestly.
 *
 * A real Chromium, the repo's own declared User-Agent, robots.txt already
 * checked, and a minimum 8s gap between pages. There is no retry, no stealth
 * plugin, no UA rotation, no cookie import, no proxy and no challenge solving.
 *
 * The first block ends the run. A 403, a 429, a 5xx or any Cloudflare
 * challenge marker stops everything immediately and reports what happened --
 * the point of this script is to find out whether we are welcome, not to keep
 * asking until we get in.
 *
 *   node scripts/render_pack.mjs                 # the priority categories
 *   node scripts/render_pack.mjs --all           # every page in the list
 *   node scripts/render_pack.mjs --limit 5
 */
import { mkdir, stat, readFile, readdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const playwrightModule = await import(
  pathToFileURL(
    resolve(import.meta.dirname, '..', 'packages', 'widget', 'node_modules', 'playwright', 'index.js'),
  ).href
)
const { chromium } = playwrightModule.default ?? playwrightModule

const ROOT = resolve(import.meta.dirname, '..')
const PACK = resolve(ROOT, 'var', 'supplied', 'pack-01')
const PAGE_LIST = resolve(ROOT, 'docs', 'PAGES_TO_SAVE.md')

const UA = 'AUraBot/0.2 (+https://www.au.bank.in; AU Bank knowledge ingestion)'
const PACE_MS = 8000
const PRIORITY = new Set([
  'schedule-of-charges',
  'credit-card',
  'credit-card-mitc',
  'savings-account',
  'personal-loan',
  'faq',
])
const CHALLENGE_MARKERS = [
  'just a moment',
  'checking your browser',
  'cf-browser-verification',
  'cf_chl',
  'attention required',
  'enable javascript and cookies to continue',
]
// A PDF under this much extractable text is almost certainly an image-only
// print or an error page, and must not enter the corpus as though it were
// content.
const MIN_TEXT_CHARS = 200

const args = process.argv.slice(2)
const wantAll = args.includes('--all')
const limitAt = args.indexOf('--limit')
const limit = limitAt >= 0 ? Number(args[limitAt + 1]) : Infinity

// --- read the issued list, keeping each row's category heading -------------
const rowRe = /^\|\s*\[.?\]\s*\|\s*(\d+)\s*\|\s*<([^>]+)>\s*\|\s*`([^`]+)`\s*\|/
const headingRe = /^###\s+([a-z0-9-]+)\s*\(/i
const pages = []
let category = 'unknown'
for (const line of (await readFile(PAGE_LIST, 'utf8')).split('\n')) {
  const heading = headingRe.exec(line.trim())
  if (heading) {
    category = heading[1]
    continue
  }
  const row = rowRe.exec(line.trim())
  if (row) pages.push({ nn: row[1], url: row[2].trim(), filename: row[3].trim(), category })
}

const existing = new Set(await readdir(PACK).catch(() => []))
const queue = pages
  .filter((p) => wantAll || PRIORITY.has(p.category))
  .filter((p) => !existing.has(p.filename))
  .slice(0, limit)

console.log(`page list   ${pages.length} pages, ${queue.length} to fetch`)
console.log(`pack        ${PACK}`)
console.log(`pace        ${PACE_MS / 1000}s between pages, no retries\n`)

await mkdir(PACK, { recursive: true })
const browser = await chromium.launch({ headless: true })
const context = await browser.newContext({ userAgent: UA })

const saved = []
const rejected = []
let stoppedBy = null

for (const [index, page_] of queue.entries()) {
  if (index > 0) await new Promise((r) => setTimeout(r, PACE_MS))
  const page = await context.newPage()
  try {
    const response = await page.goto(page_.url, { waitUntil: 'domcontentloaded', timeout: 45000 })
    const status = response ? response.status() : 0
    const html = ((await page.content()) || '').toLowerCase()
    const challenge = CHALLENGE_MARKERS.filter((m) => html.includes(m))

    if (status === 403 || status === 429 || status >= 500) {
      stoppedBy = `HTTP ${status} on ${page_.url}`
      break
    }
    if (challenge.length > 0) {
      stoppedBy = `challenge page on ${page_.url} (${challenge.join(', ')})`
      break
    }
    if (status !== 200) {
      rejected.push({ ...page_, reason: `HTTP ${status}` })
      console.log(`  ${page_.filename}  REJECT  HTTP ${status}`)
      continue
    }

    await page.waitForTimeout(2500)
    const out = resolve(PACK, page_.filename)
    await page.pdf({ path: out, format: 'A4', printBackground: true })
    const size = (await stat(out)).size
    const text = (await page.evaluate(() => document.body?.innerText || '')).trim()

    if (size === 0 || text.length < MIN_TEXT_CHARS) {
      rejected.push({ ...page_, reason: `pdf ${size} bytes, ${text.length} chars of text` })
      console.log(`  ${page_.filename}  REJECT  ${size}B / ${text.length} chars`)
      continue
    }
    saved.push({ ...page_, size, chars: text.length })
    console.log(`  ${page_.filename}  ok  ${(size / 1024).toFixed(0)}KB / ${text.length} chars`)
  } catch (error) {
    rejected.push({ ...page_, reason: error.message.split('\n')[0] })
    console.log(`  ${page_.filename}  REJECT  ${error.message.split('\n')[0]}`)
  } finally {
    await page.close()
  }
}

await browser.close()

console.log(`\nsaved     ${saved.length}`)
console.log(`rejected  ${rejected.length}`)
for (const r of rejected) console.log(`   ${r.filename}  ${r.reason}`)
if (stoppedBy) {
  console.log(`\nSTOPPED on first block: ${stoppedBy}`)
  console.log('No retry was attempted and none should be. Use scripts/pack_helper.py')
  console.log('to save the remaining pages by hand from a browser.')
}
process.exit(stoppedBy ? 1 : 0)
