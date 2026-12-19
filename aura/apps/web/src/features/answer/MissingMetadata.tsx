import { EyeOff } from 'lucide-react'

import { cn } from '@/lib/cn'
import { fieldLabel } from '@/lib/format'

/**
 * What a source could not tell us.
 *
 * Driven entirely by the backend's `missing_fields` / `citation_gaps` arrays —
 * never by checking whether a value is null client-side. The backend
 * distinguishes "this document has no effective date" from "this field was not
 * requested", and only it knows which. Re-deriving the list here would quietly
 * turn an omission into a claim about the document.
 *
 * This renders as a visible, neutral statement rather than a warning. A
 * missing effective date is a fact about the corpus, not an error.
 */
export function MissingMetadata({
  fields,
  className,
  label = 'Not stated by this source',
}: {
  fields: string[]
  className?: string
  label?: string
}) {
  if (fields.length === 0) return null

  return (
    <div
      className={cn(
        'flex items-start gap-2 rounded-md bg-unavailable-soft px-2.5 py-2 text-xs text-ink-muted',
        className,
      )}
    >
      <EyeOff className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-subtle" aria-hidden="true" />
      <p>
        <span className="font-medium text-ink-muted">{label}: </span>
        {fields.map(fieldLabel).join(', ')}
      </p>
    </div>
  )
}
