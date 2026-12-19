/**
 * Capture the demo screenshots from the running application.
 *
 * Run the stack first (`./scripts/dev_up.sh`), then:
 *
 *     node --experimental-default-type=module scripts/capture_screenshots.mjs
 *
 * Playwright comes from `packages/widget`, which already depends on it for the
 * widget's browser tests; this script does not add a dependency.
 *
 * Every image is a real page in a real browser against the real API. Nothing
 * here injects a response, stubs a fetch or edits the DOM — a screenshot that
 * showed an answer the backend did not produce would be the one artefact in
 * this repository that could not be checked against anything.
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
const MOBILE = { width: 390, height: 844 }

mkdirSync(OUT, { recursive: true })

/** Wait for the composer, which only exists once the app has mounted. */
async function ready(page) {
  await page.getByRole('textbox').first().waitFor({ state: 'visible', timeout: 30_000 })
}

async function shot(page, name) {
  const path = join(OUT, `${name}.png`)
  await page.screenshot({ path, fullPage: false })
  console.log(`  saved ${name}.png`)
}

/** Ask a question and wait for the pending bubble to resolve. */
async function ask(page, question) {
  const box = page.getByRole('textbox').first()
  await box.click()
  await box.fill(question)
  await box.press('Enter')
  await page
    .getByText('Searching the document corpus')
    .waitFor({ state: 'hidden', timeout: 120_000 })
    .catch(() => {})
  await page.waitForTimeout(1200)
}

async function newThread(page) {
  await page.getByRole('button', { name: 'New conversation' }).first().click()
  await page.waitForTimeout(600)
}

const browser = await chromium.launch()
const results = []

async function capture(name, viewport, run) {
  const context = await browser.newContext({ viewport })
  const page = await context.newPage()
  try {
    await page.goto(BASE, { waitUntil: 'domcontentloaded' })
    await ready(page)
    await run(page)
    await shot(page, name)
    results.push([name, 'captured'])
  } catch (error) {
    console.error(`  FAILED ${name}: ${error.message}`)
    results.push([name, `failed: ${error.message}`])
  } finally {
    await context.close()
  }
}

console.log(`Capturing against ${BASE}`)

// 1. Welcome screen.
await capture('01-welcome-desktop', DESKTOP, async (page) => {
  await page.waitForTimeout(1500)
})

// 2. A grounded answer with citations and the sources panel.
await capture('02-conversation-sources-desktop', DESKTOP, async (page) => {
  await ask(page, 'What is the debit card annual fee?')
  const marker = page.getByRole('button', { name: /^Show source 1/ }).first()
  if (await marker.isVisible().catch(() => false)) await marker.click()
  await page.waitForTimeout(800)
})

// 3. The same conversation on a phone, with the sources sheet raised.
await capture('03-conversation-sheet-mobile', MOBILE, async (page) => {
  await ask(page, 'What is the debit card annual fee?')
  const marker = page.getByRole('button', { name: /^Show source 1/ }).first()
  if (await marker.isVisible().catch(() => false)) await marker.click()
  await page.waitForTimeout(800)
})

// 4. Product comparison.
await capture('04-comparison-card', DESKTOP, async (page) => {
  await ask(page, 'Compare the savings account and the current account')
})

// 5. EMI calculator: the input form, then the computed result.
await capture('05-emi-calculator', DESKTOP, async (page) => {
  await ask(page, 'Calculate the EMI for a loan')
  // Field names are the ones the form actually renders. The calculator
  // deliberately refuses to assume a rate, so all three must be supplied
  // before the button enables.
  // Scoped to the transcript and matched exactly: the sidebar lists this
  // thread under the title "Calculate the EMI for a loan", and a substring
  // match on "Calculate" picks that conversation link instead of the form.
  const form = page.getByRole('main').getByRole('form', { name: 'Loan inputs' })
  const amount = form.getByLabel('Loan amount')
  if (await amount.isVisible().catch(() => false)) {
    await amount.fill('500000')
    await form.getByLabel('Annual interest rate').fill('9.5')
    await form.getByLabel('Tenure').fill('60')
    await form.getByRole('button', { name: 'Calculate', exact: true }).click()
    await page
      .getByText('Searching the document corpus')
      .waitFor({ state: 'hidden', timeout: 60_000 })
      .catch(() => {})
    await page.waitForTimeout(2500)
  }
})

// 6. Abstention.
//
// Verified to return `insufficient_evidence`. Most banking phrasings do *not*
// abstain against the sample corpus — the evidence thresholds are uncalibrated
// structural defaults, which the answer card says itself — so the question
// here is one checked against the live API rather than assumed to fail.
await capture('06-not-found', DESKTOP, async (page) => {
  await ask(page, 'What is the lock-in period on a tax-saver fixed deposit?')
})

// 7. Account-specific handoff.
await capture('07-secure-handoff', DESKTOP, async (page) => {
  await ask(page, 'Why was my card declined yesterday?')
})

// 8. Refusal / out of scope.
//
// A genuinely out-of-domain question, verified to return
// `intent: out_of_scope, status: refused`. A prompt-injection string is *not*
// used here: the backend ignores the injected instruction, but it routes the
// question to the FAQ workflow, so the screen it produces is the abstention
// in image 06 rather than a refusal. Labelling that as a refusal would claim
// a behaviour the system does not have.
await capture('08-refusal', DESKTOP, async (page) => {
  await ask(page, 'What is the weather tomorrow?')
})

// 9-11. The widget on its fictional host page.
async function captureEmbed(name, viewport, run) {
  const context = await browser.newContext({ viewport })
  const page = await context.newPage()
  try {
    await page.goto(`${BASE}/embed-demo`, { waitUntil: 'domcontentloaded' })
    await page.getByText('Northwind Bank').first().waitFor({ timeout: 30_000 })
    await page.waitForTimeout(1200)
    await run(page)
    await shot(page, name)
    results.push([name, 'captured'])
  } catch (error) {
    console.error(`  FAILED ${name}: ${error.message}`)
    results.push([name, `failed: ${error.message}`])
  } finally {
    await context.close()
  }
}

await captureEmbed('09-widget-closed', DESKTOP, async () => {})

await captureEmbed('10-widget-open', DESKTOP, async (page) => {
  await page.getByRole('button', { name: 'Open AUra' }).click()
  await page.waitForTimeout(1500)
})

await captureEmbed('11-widget-integration', DESKTOP, async (page) => {
  await page.getByText('Integration').first().scrollIntoViewIfNeeded()
  await page.waitForTimeout(600)
})

// 12. Admin dashboard.
{
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  try {
    await page.goto(`${BASE}/admin/crawl`, { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(4000)
    await shot(page, '12-admin-dashboard')
    results.push(['12-admin-dashboard', 'captured'])
  } catch (error) {
    console.error(`  FAILED admin: ${error.message}`)
    results.push(['12-admin-dashboard', `failed: ${error.message}`])
  } finally {
    await context.close()
  }
}

await browser.close()

console.log('\nSummary')
for (const [name, outcome] of results) console.log(`  ${name}: ${outcome}`)
const failed = results.filter(([, outcome]) => outcome !== 'captured')
if (failed.length > 0) process.exitCode = 1
