import { cn } from '@/lib/cn'

/**
 * The AUra mark, drawn as inline SVG rather than loaded from the PNG.
 *
 * `brand/README.md` records that no SVG exists yet and that the raster lockup
 * softens when scaled. It also records a trap: the three dots in the speech
 * bubble are holes in the alpha channel, not white pixels, so the PNG shows
 * its background through them on any non-white surface — exactly what the
 * purple sidebar is. Drawing the mark fixes both: it scales cleanly and the
 * dots are explicit fills.
 *
 * Colours are the measured values from the asset.
 */
export function LogoMark({ className, onDark = false }: { className?: string; onDark?: boolean }) {
  return (
    <svg
      viewBox="0 0 48 48"
      className={cn('h-8 w-8', className)}
      role="img"
      aria-label="AUra"
      fill="none"
    >
      {/* Outer orange arc — the motion sweep behind the bubble. */}
      <path
        d="M10.5 30.5C5.5 26 5 17.5 11.5 12.5C18 7.5 27.5 8.5 32 13"
        stroke="#F68025"
        strokeWidth="3.2"
        strokeLinecap="round"
      />
      {/* Motion ticks. */}
      <path
        d="M33.5 6.5L32 10M38.5 9L36 11.8M41.5 13.5L38 15"
        stroke="#F68025"
        strokeWidth="2.6"
        strokeLinecap="round"
      />
      {/* Speech bubble. */}
      <path
        d="M24 13C32.2843 13 39 18.1573 39 24.5C39 30.8427 32.2843 36 24 36C22.4 36 20.86 35.81 19.42 35.46L13.5 39.5L14.2 33.2C11 30.98 9 27.94 9 24.5C9 18.1573 15.7157 13 24 13Z"
        fill={onDark ? '#8E3C95' : '#702177'}
      />
      {/* The three dots: explicit fills, never knockouts. */}
      <circle cx="17.5" cy="24.5" r="2.4" fill="#FFFFFF" />
      <circle cx="24" cy="24.5" r="2.4" fill="#FFFFFF" />
      <circle cx="30.5" cy="24.5" r="2.4" fill="#FFFFFF" />
    </svg>
  )
}

/** Horizontal lockup: mark plus wordmark. */
export function Logo({ className, onDark = false }: { className?: string; onDark?: boolean }) {
  return (
    <span className={cn('inline-flex items-center gap-2', className)}>
      <LogoMark onDark={onDark} />
      <span
        className={cn(
          'text-[1.35rem] font-bold leading-none tracking-tight',
          onDark ? 'text-white' : 'text-brand-800',
        )}
      >
        AU<span className={onDark ? 'text-brand-200' : 'text-brand-600'}>ra</span>
      </span>
    </span>
  )
}
