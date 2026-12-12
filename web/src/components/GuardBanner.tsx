import { ShieldAlert } from 'lucide-react'
import type { Blocked } from '@/lib/api'

/** D16: banner naming the PII type (never the value), source-aware. */
export function GuardBanner({ blocked }: { blocked: Blocked }) {
  if (!blocked) return null
  const text = blocked.source === 'user'
    ? `Blocked: your message contained a ${blocked.label}. Nothing was sent to the language model.`
    : `Blocked: redaction gap detected (${blocked.label}). Nothing was sent; this is logged as a bug to fix.`
  return (
    <div role="alert" className="flex items-center gap-2 rounded-md border border-destructive/50 bg-destructive/10 px-3 py-2 text-sm text-destructive">
      <ShieldAlert className="size-4 shrink-0" /> {text}
    </div>
  )
}
