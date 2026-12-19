/**
 * Screenshots for Request AC: corpus isolation, answer status, rendering.
 *
 * Run the stack first, then point this at an API running in a known corpus
 * mode and say which one:
 *
 *     AURA_SHOT_MODE=submission  node --experimental-default-type=module scripts/capture_request_ac.mjs
 *     AURA_SHOT_MODE=development node --experimental-default-type=module scripts/capture_request_ac.mjs
 *
 * The mode is passed in rather than detected because the browser cannot see
 * it: it is a server-side setting, and a screenshot that guessed wrong would
 * be mislabelled evidence. Start the API with `AURA_CORPUS_MODE` set to the
 * same value.
 *
 * As with `capture_screenshots.mjs`, every image is a real page in a real
 * browser against the real API. Nothing injects a response or edits the DOM.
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
const MODE = process.env.AURA_SHOT_MODE ?? 'submission'
const OUT = join(root, 'docs/screenshots')
const DESKTOP = { width: 1440, height: 900 }

if (MODE !== 'submission' && MODE !== 'development') {
  throw new Error(`AURA_SHOT_MODE must be submission or development, got ${JSON.stringify(MODE)}`)
}

mkdirSync(OUT, { recursive: true })

async function ready(page) {
  await page.getByRole('textbox').first().waitFor({ state: 'visible', timeout: 30_000 })
}

async function ask(page, question) {
  const box = page.getByRole('textbox').first()
  await box.click()
  await box.fill(question)
  await box.press('Enter')
  await page
    .getByText('Searching the document corpus')
    .waitFor({ state: 'hidden', timeout: 120_000 })
    .catch(() => {})
  await page.waitForTimeout(1500)
}

const browser = await chromium.launch()
const results = []

async function capture(name, run) {
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  try {
    await page.goto(BASE, { waitUntil: 'domcontentloaded' })
    await ready(page)
    await run(page)
    await page.screenshot({ path: join(OUT, `${name}.png`), fullPage: false })

    // Read back what is actually on screen. A screenshot proves what was
    // rendered; this proves what it said, in a form a report can quote.
    //
    // Only submission mode is held to it. Development mode is *expected* to
    // show the synthetic fixture -- that is the whole reason those two images
    // exist -- so flagging it there would make the check noise, and a check
    // that cries wolf on its own expected output stops being read.
    const text = await page.locator('main').innerText()
    const leaked = ['Example Bank', 'sample-rupees', 'FICTIONAL', 'Testbank'].filter((needle) =>
      text.includes(needle),
    )

    if (MODE === 'submission') {
      results.push([name, leaked.length ? `LEAKED: ${leaked.join(', ')}` : 'clean'])
      console.log(`  saved ${name}.png  ${leaked.length ? `LEAKED ${leaked}` : 'no synthetic text'}`)
    } else {
      // Asserted in the other direction: these images are evidence only if
      // the fixture actually rendered. An empty one would prove nothing.
      const shown = leaked.length ? `synthetic fixture shown (expected)` : 'NOTHING RENDERED'
      results.push([name, leaked.length ? shown : `failed: ${shown}`])
      console.log(`  saved ${name}.png  ${shown}`)
    }
  } catch (error) {
    console.error(`  FAILED ${name}: ${error.message}`)
    results.push([name, `failed: ${error.message}`, 0])
  } finally {
    await context.close()
  }
}

console.log(`Capturing against ${BASE} in ${MODE} mode`)

if (MODE === 'submission') {
  // The reported defect, re-asked. Previously: "Completed / Answered" over
  // "Example Bank — Sample Schedule of Charges (FICTIONAL)".
  await capture('ac-01-fees-empty-corpus-submission', async (page) => {
    await ask(page, 'What are the fees and charges?')
  })

  // The same content reached by different wording. The first question was
  // already abstaining before corpus isolation, because the heading filter
  // removed its claims; this one was still answering from the sample.
  await capture('ac-02-maintenance-charge-submission', async (page) => {
    await ask(page, 'What is the annual maintenance charge?')
  })

  // A question the corpus could not answer even when populated, so the
  // empty-corpus message is distinguishable from an ordinary abstention.
  await capture('ac-03-abstention-detail-submission', async (page) => {
    await ask(page, 'What is the minimum quarterly balance for a savings account?')
  })
} else {
  // Development mode, against the clearly-labelled synthetic fixture. These
  // exist to show the *rendering* fixes on real API data -- Markdown rendered
  // rather than printed, and source metadata shown or labelled unavailable.
  // They are not demo screenshots and the filenames say so.
  await capture('ac-04-markdown-rendering-development', async (page) => {
    await ask(page, 'What is the annual maintenance charge?')
  })

  await capture('ac-05-source-metadata-development', async (page) => {
    await ask(page, 'What is the annual maintenance charge?')
    const marker = page.getByRole('button', { name: /^Show source 1/ }).first()
    if (await marker.isVisible().catch(() => false)) await marker.click()
    await page.waitForTimeout(1000)
  })
}

await browser.close()

console.log('\nResults')
for (const [name, status] of results) console.log(`  ${name.padEnd(42)} ${status}`)

const failed = results.filter(([, status]) => status.startsWith('failed') || status.startsWith('LEAKED'))
process.exitCode = failed.length ? 1 : 0
