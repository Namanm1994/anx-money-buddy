import { cn } from '@/lib/utils'

/** Product mark: slanted M on a green tile. Same drawing as public/favicon.svg. */
export function BrandMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 64 64" fill="none" aria-hidden="true" className={cn('size-7 shrink-0', className)}>
      <defs>
        <linearGradient id="brand-g" x1="0" y1="0" x2="64" y2="64" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#3fd69a" />
          <stop offset="1" stopColor="#16a06a" />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="15" fill="url(#brand-g)" />
      <path d="M18 46V18l14 16 14-16v28" transform="translate(6.8 0) skewX(-12)" stroke="#06140e" strokeWidth="7.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}
