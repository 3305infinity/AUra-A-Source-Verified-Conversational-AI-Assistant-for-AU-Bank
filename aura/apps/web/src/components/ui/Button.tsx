import { forwardRef, type ButtonHTMLAttributes } from 'react'

import { cn } from '@/lib/cn'

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger'
type Size = 'sm' | 'md' | 'icon'

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant
  size?: Size
}

/**
 * Note on the accent colour: the primary button is purple, not orange.
 * `#F68025` on white is 2.61:1 and cannot legally carry label text — it is
 * reserved for fills, rings and icons. See `brand/README.md`.
 */
const VARIANTS: Record<Variant, string> = {
  primary:
    'bg-brand-800 text-white hover:bg-brand-700 active:bg-brand-900 disabled:bg-brand-800/40',
  secondary:
    'bg-white text-brand-800 ring-1 ring-inset ring-hairline hover:bg-brand-50 hover:ring-brand-200 disabled:text-ink-subtle',
  ghost: 'text-ink-muted hover:bg-brand-50 hover:text-brand-800 disabled:text-ink-subtle',
  danger: 'bg-white text-conflict ring-1 ring-inset ring-conflict/30 hover:bg-conflict-soft',
}

const SIZES: Record<Size, string> = {
  sm: 'h-8 gap-1.5 px-3 text-xs font-medium',
  md: 'h-10 gap-2 px-4 text-sm font-medium',
  icon: 'h-9 w-9 justify-center',
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'secondary', size = 'md', className, type = 'button', ...props },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      className={cn(
        'inline-flex items-center rounded-lg transition-colors duration-150',
        'disabled:cursor-not-allowed',
        VARIANTS[variant],
        SIZES[size],
        className,
      )}
      {...props}
    />
  )
})
