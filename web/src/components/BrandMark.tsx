import { cn } from '@/lib/utils'

/** Product mark: green lowercase m tilted 40° on a white tile, green dot bottom right. Uses public/favicon.svg so both stay identical. */
export function BrandMark({ className }: { className?: string }) {
  return <img src="/favicon.svg" alt="" aria-hidden="true" className={cn('size-7 shrink-0', className)} />
}
