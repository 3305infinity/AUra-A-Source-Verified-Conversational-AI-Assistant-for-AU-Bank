import { cn } from '@/lib/cn'

/** Indeterminate progress. Decorative: the accessible text lives beside it. */
export function Spinner({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        'inline-block h-4 w-4 animate-spin rounded-full border-2 border-brand-200 border-t-brand-700',
        className,
      )}
    />
  )
}

/** The three-dot bubble from the logo, used while an answer is being composed. */
export function TypingDots({ label }: { label: string }) {
  return (
    <span className="inline-flex items-center gap-2" role="status" aria-live="polite">
      <span className="flex items-center gap-1" aria-hidden="true">
        {[0, 1, 2].map((index) => (
          <span
            key={index}
            className="aura-dot h-1.5 w-1.5 rounded-full bg-brand-600"
            style={{ animationDelay: `${index * 0.15}s` }}
          />
        ))}
      </span>
      <span className="text-sm text-ink-muted">{label}</span>
    </span>
  )
}
