/**
 * The §A defect, photographed in both states.
 *
 * This is the one piece of evidence that needs the corpus policy to *change*
 * between the answer and the reload, so it cannot come from a single run:
 *
 *   1. With the API in **development** mode, ask a question the synthetic
 *      upload answers. A cited, grounded card is stored.
 *   2. Restart the API in **submission** mode.
 *   3. Reopen that same thread.
 *
 * Before the fix, step 3 served the whole card back — green, `Answered`, with
 * its claims and its Sources panel — because replay read a snapshot and never
 * asked whether it was still true. That is how `Example Everyday Savings` and
 * `4,321 sample-rupees` kept appearing after submission mode had already
 * stopped retrieving them.
 *
 * Run it in two halves, around the restart:
 *
 *     AURA_PHASE=ask    node scripts/capture_withheld_replay.mjs   # dev mode
 *     <restart the API in submission mode>
 *     AURA_PHASE=replay node scripts/capture_withheld_replay.mjs
 *
 * `ask` writes the thread title to var/run/withheld-thread.txt so `replay`
 * can find it without guessing.
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '..')
const require = createRequire(join(root, 'packages/widget/package.json'))
const { chromium } = require('playwright')

const BASE = process.env.AURA_DEMO_URL ?? 'http://[::1]:5173'
const PHASE = process.env.AURA_PHASE ?? 'ask'
const OUT = join(root, 'docs/screenshots')
const MARKER = join(root, 'var/run/withheld-thread.txt')
const DESKTOP = { width: 1440, height: 900 }

// Distinctive enough to find again in a sidebar holding a hundred threads,
// and clearly a question about the synthetic fixture rather than AU Bank.
const QUESTION = 'What is the annual maintenance charge on the debit card?'

mkdirSync(join(root, 'var/run'), { recursive: true })
mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch()
const context = await browser.newContext({ viewport: DESKTOP })
const page = await context.newPage()

await page.goto(BASE, { waitUntil: 'domcontentloaded' })
await page.getByRole('textbox').first().waitFor({ state: 'visible', timeout: 30_000 })

if (PHASE === 'ask') {
  const box = page.getByRole('textbox').first()
  await box.click()
  await box.fill(QUESTION)
  await box.press('Enter')
  await page
    .getByText('Searching the document corpus')
    .waitFor({ state: 'hidden', timeout: 120_000 })
    .catch(() => {})
  await page.waitForTimeout(2500)

  await page.screenshot({ path: join(OUT, 'ad-19a-answered-in-development.png') })

  const text = await page.locator('main').innerText()
  // This image is evidence only if the fixture actually answered. An empty
  // one would prove nothing about what the fix later withholds.
  const grounded = /Example Bank|sample-rupees|FICTIONAL|Testbank/.test(text)
  writeFileSync(MARKER, QUESTION, 'utf-8')
  console.log(
    grounded
      ? 'ask: grounded answer from the synthetic fixture, stored. Restart in submission mode, then run with AURA_PHASE=replay.'
      : 'ask: NOTHING RENDERED from the fixture — the replay half would prove nothing.',
  )
  process.exitCode = grounded ? 0 : 1
} else {
  const question = readFileSync(MARKER, 'utf-8').trim()
  const thread = page.getByRole('button', { name: new RegExp(`^${question.slice(0, 30)}`) }).first()
  await thread.click()
  await page.waitForTimeout(2500)

  await page.screenshot({ path: join(OUT, 'ad-19b-withheld-in-submission.png') })

  const text = await page.locator('main').innerText()
  const leaked = ['Example Bank', 'sample-rupees', 'FICTIONAL', 'Testbank'].filter((n) =>
    text.includes(n),
  )
  const withdrawn = await page
    .getByTestId('evidence-withdrawn')
    .isVisible()
    .catch(() => false)

  console.log(`replay: withdrawal notice ${withdrawn ? 'shown' : 'MISSING'}`)
  console.log(`replay: synthetic text ${leaked.length ? `LEAKED ${leaked}` : 'absent'}`)
  process.exitCode = withdrawn && leaked.length === 0 ? 0 : 1
}

await browser.close()
