/**
 * Drive the running dev server and capture screenshots.
 *
 * Development utility, not part of the app or its build. Playwright is not a
 * saved dependency — install it on demand:
 *
 *   npm install --no-save playwright && npx playwright install chromium
 *   node scripts/screenshot.mjs
 *
 * Requires the dev server and a backend already running.
 */
import { chromium } from 'playwright'

const BASE = process.env.AURA_WEB_URL ?? 'http://localhost:5173'
const OUT = process.env.AURA_SHOT_DIR ?? 'shots'
const TIMEOUT = 120_000

const browser = await chromium.launch()

async function shot(page, name) {
  await page.screenshot({ path: `${OUT}/${name}.png`, fullPage: false })
  console.log(`captured ${name}`)
}

const desktop = await browser.newContext({ viewport: { width: 1440, height: 900 } })
const page = await desktop.newPage()
page.on('console', (m) => m.type() === 'error' && console.log('CONSOLE ERROR:', m.text()))
page.on('pageerror', (e) => console.log('PAGE ERROR:', e.message))

await page.goto(BASE, { waitUntil: 'networkidle' })
await shot(page, '01-welcome')

async function ask(question) {
  await page.getByRole('textbox').fill(question)
  await page.getByRole('textbox').press('Enter')
}

// Grounded FAQ answer with claim-level citations.
await ask('What is the annual debit card fee?')
await page.getByText('Answered', { exact: true }).waitFor({ timeout: TIMEOUT })
await shot(page, '02-answer')

await page.getByRole('button', { name: /source/ }).first().click()
await page.waitForTimeout(300)
await shot(page, '03-citations')

// EMI calculation with every input supplied in the question.
await ask('Calculate EMI for a loan of 500000 at 10.5% for 60 months')
await page.getByText('EMI per month').waitFor({ timeout: TIMEOUT })
await page.waitForTimeout(400)
await shot(page, '04-emi')

// needs_input: the inline form collects what the backend asked for.
await ask('Calculate EMI for a loan.')
await page.getByText('More detail needed').waitFor({ timeout: TIMEOUT })
await page.waitForTimeout(300)
await shot(page, '05-needs-input')

await page.getByLabel('Loan amount').fill('750000')
await page.getByLabel('Annual interest rate').fill('9.25')
await page.getByLabel('Tenure').fill('84')
await page.getByRole('button', { name: 'Calculate' }).click()
await page.getByText('EMI per month').last().waitFor({ timeout: TIMEOUT })
await page.waitForTimeout(400)
await shot(page, '06-emi-resolved')

// Product comparison.
await ask('Compare savings account options.')
await page.waitForTimeout(3000)
await shot(page, '07-comparison')

// Account handoff.
await ask('Why was my card declined on my account?')
await page.getByText('This needs an authenticated channel').waitFor({ timeout: TIMEOUT })
await page.waitForTimeout(400)
await shot(page, '08-handoff')

// Tools route.
await page.getByRole('link', { name: /calculators and workflows/i }).click()
await page.waitForTimeout(400)
await shot(page, '09-tools')

// Mobile.
const mobile = await browser.newContext({ viewport: { width: 390, height: 844 } })
const small = await mobile.newPage()
await small.goto(BASE, { waitUntil: 'networkidle' })
await shot(small, '10-mobile-welcome')
await small.getByRole('button', { name: /expand sidebar/i }).click()
await small.waitForTimeout(400)
await shot(small, '11-mobile-sidebar')

await browser.close()
console.log('done')
