/**
 * One honest attempt to render a single AU Bank page and save it as a PDF.
 *
 * This is a probe, not a crawler. It fetches exactly one URL, with the repo's
 * own declared User-Agent, and stops. There is no retry, no stealth plugin, no
 * UA rotation, no cookie import, no proxy and no challenge solving. If the
 * edge refuses us, that is the answer, and the answer is reported rather than
 * worked around.
 *
 * Run from packages/widget so Playwright resolves:
 *   node ../../scripts/probe_render_one.mjs <url> <out.pdf>
 */
import { mkdir, stat } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

// Playwright lives in packages/widget, and ESM resolves from this file's own
// directory rather than the cwd. Import it by path instead of adding a
// dependency to the repo root for a one-shot probe.
// Playwright is CommonJS, so under a dynamic import its exports arrive on
// `.default` rather than as named bindings.
const playwrightModule = await import(
  pathToFileURL(
    resolve(import.meta.dirname, '..', 'packages', 'widget', 'node_modules', 'playwright', 'index.js'),
  ).href
)
const { chromium } = playwrightModule.default ?? playwrightModule

// The identity the repo declares everywhere else. Not spoofed, not rotated.
const UA = 'AUraBot/0.2 (+https://www.au.bank.in; AU Bank knowledge ingestion)'

// Phrases that mean "you are being challenged". Seeing any of these is a stop
// condition, not a thing to wait out.
const CHALLENGE_MARKERS = [
  'just a moment',
  'checking your browser',
  'cf-browser-verification',
  'cf_chl',
  'attention required',
  'enable javascript and cookies to continue',
  'ray id',
]

const url = process.argv[2]
const out = process.argv[3]
if (!url || !out) {
  console.error('usage: node probe_render_one.mjs <url> <out.pdf>')
  process.exit(2)
}

// page.pdf() is a headless-only Chromium capability in Playwright; in headed
// mode it throws. Headless is therefore a technical requirement of saving a
// PDF at all, not an attempt to look like anything we are not.
const browser = await chromium.launch({ headless: true })
const context = await browser.newContext({ userAgent: UA })
const page = await context.newPage()

let verdict = 'unknown'
try {
  const response = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45000 })
  const status = response ? response.status() : 0
  const body = (await page.content()) || ''
  const haystack = body.toLowerCase()
  const challenge = CHALLENGE_MARKERS.filter((m) => haystack.includes(m))
  const title = await page.title().catch(() => '')

  console.log(`url        ${url}`)
  console.log(`status     ${status}`)
  console.log(`title      ${title.slice(0, 90)}`)
  console.log(`html bytes ${body.length}`)
  console.log(`challenge  ${challenge.length ? challenge.join(', ') : 'none detected'}`)

  if (status === 403 || status === 429 || status >= 500) {
    verdict = `BLOCKED: HTTP ${status}`
  } else if (challenge.length > 0) {
    verdict = `BLOCKED: challenge page (${challenge.join(', ')})`
  } else if (status !== 200) {
    verdict = `UNEXPECTED: HTTP ${status}`
  } else {
    // Only now is it worth writing a file.
    await page.waitForTimeout(2500) // let late tables render
    await mkdir(dirname(out), { recursive: true })
    await page.pdf({ path: out, format: 'A4', printBackground: true })
    const size = (await stat(out)).size
    const text = await page.evaluate(() => document.body?.innerText || '')
    console.log(`pdf bytes  ${size}`)
    console.log(`page text  ${text.trim().length} chars`)
    verdict =
      size > 0 && text.trim().length > 200
        ? 'OK'
        : `REJECT: pdf ${size} bytes, ${text.trim().length} chars of text`
  }
} catch (error) {
  verdict = `ERROR: ${error.message.split('\n')[0]}`
} finally {
  await browser.close()
}

console.log(`verdict    ${verdict}`)
process.exit(verdict === 'OK' ? 0 : 1)
