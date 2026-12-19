import { Calculator, Code2, Landmark } from 'lucide-react'

import type { CalculationInputs, EmiResult, FdResult } from '@/lib/api/assistantTypes'
import { formatIndianDecimal, formatRupees } from '@/lib/money'

/**
 * An EMI or FD calculation returned by the backend.
 *
 * ## Every number here is a string, and that is deliberate
 *
 * The backend computes with `Decimal` and serialises to a JSON string. These
 * values are never parsed, never re-rounded and never run through
 * `toLocaleString`. Converting `"10746.95"` to a JavaScript number to format
 * it would reintroduce binary floating point into a figure a user may act on,
 * and the backend has already decided the precision.
 *
 * Digit grouping goes through `lib/money.ts`, which moves characters and does
 * no arithmetic, so `₹50,00,000` and `5000000` are the same string with
 * commas in it. `50,00,000` is how the figure is written in India, and an
 * ungrouped seven-digit number is genuinely hard to read off a screen — but
 * that is a presentation change only, and the digits are identical.
 *
 * ## Why `inferred_fields` is shown
 *
 * The backend parses amounts out of free text ("EMI for 5 lakh at 10.5%").
 * When it does, the user never explicitly confirmed those inputs — so the ones
 * it inferred are marked, because a misparsed principal produces a confident
 * and completely wrong instalment.
 */
export function CalculationResult({
  emi,
  fd,
  inputs,
}: {
  emi: EmiResult | null
  fd: FdResult | null
  inputs: CalculationInputs | null
}) {
  if (!emi && !fd) return null

  const inferred = new Set(inputs?.inferred_fields ?? [])

  return (
    <section className="rounded-xl border border-brand-200 bg-brand-50 p-4">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-brand-800">
        {emi ? (
          <Calculator className="h-4 w-4" aria-hidden="true" />
        ) : (
          <Landmark className="h-4 w-4" aria-hidden="true" />
        )}
        {emi ? 'Monthly instalment' : 'Maturity value'}
      </h3>

      {emi && (
        <>
          <Headline label="EMI per month" value={formatRupees(emi.monthly_emi)} />
          <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-3">
            <Figure
              label="Principal"
              value={formatRupees(emi.principal)}
              flagged={inferred.has('principal')}
            />
            <Figure
              label="Rate"
              value={`${formatIndianDecimal(emi.annual_rate_percent)}% p.a.`}
              flagged={inferred.has('annual_rate_percent')}
            />
            <Figure
              label="Tenure"
              value={`${emi.tenure_months} months`}
              flagged={inferred.has('tenure_months')}
            />
            <Figure label="Total repayment" value={formatRupees(emi.total_payment)} />
            <Figure label="Total interest" value={formatRupees(emi.total_interest)} />
          </dl>
        </>
      )}

      {fd && (
        <>
          <Headline label="Maturity amount" value={formatRupees(fd.maturity_amount)} />
          <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-3">
            <Figure
              label="Principal"
              value={formatRupees(fd.principal)}
              flagged={inferred.has('principal')}
            />
            <Figure
              label="Rate"
              value={`${formatIndianDecimal(fd.annual_rate_percent)}% p.a.`}
              flagged={inferred.has('annual_rate_percent')}
            />
            <Figure
              label="Tenure"
              value={`${fd.tenure_months} months`}
              flagged={inferred.has('tenure_months')}
            />
            <Figure label="Compounding" value={fd.compounding.replace(/_/g, ' ')} />
            <Figure label="Interest earned" value={formatRupees(fd.interest_earned)} />
          </dl>
        </>
      )}

      {inferred.size > 0 && (
        <p className="mt-3 rounded-md bg-white/70 px-2.5 py-2 text-xs leading-5 text-ink-muted">
          <span className="font-medium">Read from your question: </span>
          {[...inferred].map((field) => field.replace(/_/g, ' ')).join(', ')}. Check these are
          what you meant before relying on the result.
        </p>
      )}

      {/* Provenance. These figures come from the deterministic calculator in
          `app/services/assistant/calculators/`, not from a language model and
          not from any AU Bank document — so neither a model's arithmetic nor a
          published rate is being implied. Stated on the card itself because
          that is what gets screenshotted and quoted. */}
      <p className="mt-3 flex items-center gap-1.5 text-[0.6875rem] text-ink-subtle">
        <Code2 className="h-3 w-3 shrink-0" aria-hidden="true" />
        Calculated by code, not by AI. Illustrative only — not an official bank quote.
      </p>
    </section>
  )
}

function Headline({ label, value }: { label: string; value: string }) {
  return (
    <div className="mt-2.5">
      <p className="text-xs text-ink-muted">{label}</p>
      {/* `tabular-nums` keeps digits aligned; the string itself is untouched. */}
      <p className="text-2xl font-semibold tabular-nums tracking-tight text-brand-800">
        {value}
      </p>
    </div>
  )
}

function Figure({
  label,
  value,
  flagged = false,
}: {
  label: string
  value: string
  flagged?: boolean
}) {
  return (
    <div>
      <dt className="text-ink-subtle">
        {label}
        {flagged && (
          <span className="ml-1 text-accent-ink" title="Inferred from your question">
            *
          </span>
        )}
      </dt>
      <dd className="font-medium tabular-nums text-ink">{value}</dd>
    </div>
  )
}
