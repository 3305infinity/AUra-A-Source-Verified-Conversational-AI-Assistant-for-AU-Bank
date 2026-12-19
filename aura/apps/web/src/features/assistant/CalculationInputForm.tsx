import { useState, type FormEvent } from 'react'

import { Button } from '@/components/ui/Button'
import type {
  CalculationInputs,
  CalculationInputsWrite,
  CompoundingFrequency,
  Intent,
} from '@/lib/api/assistantTypes'

/**
 * Collects the inputs a `needs_input` calculation is missing, then resends.
 *
 * This is the live counterpart to the disabled shell on the Tools page: the
 * backend asked for specific values, so there is a real endpoint to send them
 * to.
 *
 * ## Values are sent as strings
 *
 * `principal` and `annual_rate_percent` are `Decimal` on the backend. The raw
 * text is forwarded unparsed so the server does the conversion with full
 * precision and applies its own bounds — the frontend never computes, rounds,
 * or pre-validates a monetary amount into a float. `tenure_months` is the one
 * genuine integer, so it is parsed.
 *
 * Fields the backend already has are prefilled and still editable, since its
 * value may have been inferred from the question and misread.
 */
const COMPOUNDING_OPTIONS: { value: CompoundingFrequency; label: string }[] = [
  { value: 'monthly', label: 'Monthly' },
  { value: 'quarterly', label: 'Quarterly' },
  { value: 'half_yearly', label: 'Half-yearly' },
  { value: 'annually', label: 'Annually' },
  { value: 'simple', label: 'Simple interest' },
]

export function CalculationInputForm({
  intent,
  inputs,
  disabled = false,
  onSubmit,
}: {
  intent: Intent
  inputs: CalculationInputs | null
  disabled?: boolean
  onSubmit: (calculation: CalculationInputsWrite) => void
}) {
  const isFd = intent === 'fd_calculation'

  const [principal, setPrincipal] = useState(inputs?.principal ?? '')
  const [rate, setRate] = useState(inputs?.annual_rate_percent ?? '')
  const [tenure, setTenure] = useState(
    inputs?.tenure_months !== null && inputs?.tenure_months !== undefined
      ? String(inputs.tenure_months)
      : '',
  )
  const [compounding, setCompounding] = useState<CompoundingFrequency | ''>(
    inputs?.compounding ?? '',
  )

  const complete =
    principal.trim() !== '' && rate.trim() !== '' && tenure.trim() !== ''

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    if (!complete || disabled) return

    const tenureMonths = Number.parseInt(tenure, 10)
    onSubmit({
      principal: principal.trim(),
      annual_rate_percent: rate.trim(),
      tenure_months: Number.isNaN(tenureMonths) ? null : tenureMonths,
      compounding: isFd && compounding !== '' ? compounding : null,
    })
  }

  return (
    <form
      onSubmit={handleSubmit}
      aria-label={isFd ? 'Fixed deposit inputs' : 'Loan inputs'}
      className="rounded-xl border border-hairline bg-white p-4"
    >
      <fieldset disabled={disabled} className="space-y-3">
        <Field
          id="calc-principal"
          label={isFd ? 'Deposit amount' : 'Loan amount'}
          suffix="₹"
          placeholder={isFd ? '100000' : '500000'}
          value={principal}
          onChange={setPrincipal}
        />
        <Field
          id="calc-rate"
          label="Annual interest rate"
          suffix="% p.a."
          placeholder={isFd ? '7.25' : '10.5'}
          value={rate}
          onChange={setRate}
        />
        <Field
          id="calc-tenure"
          label="Tenure"
          suffix="months"
          placeholder={isFd ? '24' : '60'}
          value={tenure}
          onChange={setTenure}
        />

        {isFd && (
          <div>
            <label
              htmlFor="calc-compounding"
              className="block text-xs font-medium text-ink-muted"
            >
              Compounding
            </label>
            <select
              id="calc-compounding"
              value={compounding}
              onChange={(event) =>
                setCompounding(event.target.value as CompoundingFrequency | '')
              }
              className="mt-1 w-full rounded-lg border border-hairline bg-white px-3 py-2 text-sm text-ink outline-none focus:border-brand-300"
            >
              {/* The backend picks its own default when this is omitted, so
                  the empty option is not a guess on our part. */}
              <option value="">Use the standard for this product</option>
              {COMPOUNDING_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
        )}

        <div className="flex items-center gap-3">
          <Button type="submit" variant="primary" size="sm" disabled={!complete || disabled}>
            Calculate
          </Button>
          <p className="text-[0.6875rem] leading-4 text-ink-subtle">
            The rate is the one you supply. AUra does not know AU Bank&rsquo;s current rates
            and will not assume one.
          </p>
        </div>
      </fieldset>
    </form>
  )
}

function Field({
  id,
  label,
  suffix,
  placeholder,
  value,
  onChange,
}: {
  id: string
  label: string
  suffix: string
  placeholder: string
  value: string
  onChange: (value: string) => void
}) {
  return (
    <div>
      <label htmlFor={id} className="block text-xs font-medium text-ink-muted">
        {label}
      </label>
      <div className="mt-1 flex items-center gap-2">
        <input
          id={id}
          type="text"
          inputMode="decimal"
          placeholder={placeholder}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          className="w-full rounded-lg border border-hairline bg-white px-3 py-2 text-sm text-ink outline-none placeholder:text-ink-subtle focus:border-brand-300 disabled:cursor-not-allowed disabled:bg-surface-sunken"
        />
        <span className="shrink-0 text-xs text-ink-subtle">{suffix}</span>
      </div>
    </div>
  )
}
