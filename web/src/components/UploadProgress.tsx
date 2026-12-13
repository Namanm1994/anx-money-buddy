import { useEffect, useState } from 'react'
import { CircleCheck, CircleX, Circle, LoaderCircle } from 'lucide-react'
import type { IngestResult } from '@/lib/api'

/** Where an upload is. Files go one at a time, so "file 2 of 3" is real. While a file is being sent the
 *  percentage is real; while the server reads it there is no percentage to give, so the bar moves and a
 *  seconds counter runs instead of a made-up number. */
export type UploadProgressState = {
  phase: 'sending' | 'reading' | 'sorting' | 'sample'
  index: number            // 0-based file being worked on
  names: string[]          // every file in this upload
  sentPct: number          // 0-100 for the current file while sending
  done: IngestResult[]     // results of finished files, in order
  startedAt: number        // Date.now() when this step started
}

const SLOW_AFTER_S = 15

export function UploadProgress({ p }: { p: UploadProgressState }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 500)
    return () => clearInterval(t)
  }, [])
  const secs = Math.max(0, Math.floor((now - p.startedAt) / 1000))
  const total = p.names.length
  const current = p.names[p.index] ?? ''

  // overall bar: finished files, plus a small share for the bytes sent of the current one
  const fileShare = total ? 100 / total : 100
  const overall = p.phase === 'sorting' || p.phase === 'sample'
    ? 100
    : Math.min(99, p.done.length * fileShare + (p.phase === 'sending' ? (p.sentPct / 100) * fileShare * 0.25 : fileShare * 0.25))
  const busy = p.phase !== 'sending'

  const headline =
    p.phase === 'sample' ? 'Loading the sample statements'
    : p.phase === 'sorting' ? 'Sorting transactions into categories'
    : p.phase === 'sending' ? `Sending file ${p.index + 1} of ${total}: ${p.sentPct}%`
    : `Reading file ${p.index + 1} of ${total}`

  return (
    <div role="status" aria-live="polite" className="mt-6 rounded-lg border bg-card p-4">
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2 text-sm font-medium">
          <LoaderCircle className="size-4 shrink-0 animate-spin text-primary" />
          <span className="truncate">{headline}</span>
        </div>
        <span className="shrink-0 text-xs tabular-nums text-muted-foreground">{secs}s</span>
      </div>
      {(p.phase === 'sending' || p.phase === 'reading') && current && (
        <p className="mt-1 truncate text-xs text-muted-foreground">{current}</p>
      )}

      <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-muted" aria-hidden>
        <div className={`h-full rounded-full bg-primary transition-[width] duration-500 ${busy ? 'animate-pulse' : ''}`}
             style={{ width: `${Math.max(4, overall)}%` }} />
      </div>

      {total > 1 && p.phase !== 'sample' && (
        <ul className="mt-3 space-y-1 text-xs">
          {p.names.map((n, i) => {
            const r = p.done[i]
            const icon = r
              ? r.status === 'error'
                ? <CircleX className="size-3.5 text-destructive" />
                : <CircleCheck className="size-3.5 text-primary" />
              : i === p.index && p.phase !== 'sorting'
                ? <LoaderCircle className="size-3.5 animate-spin text-primary" />
                : <Circle className="size-3.5 text-muted-foreground" />
            const note = r
              ? r.status === 'added' ? `${r.transactions} transactions` : r.status === 'duplicate' ? 'already loaded' : 'could not be read'
              : i === p.index && p.phase !== 'sorting' ? (p.phase === 'sending' ? 'sending' : 'reading') : 'waiting'
            return (
              <li key={`${n}-${i}`} className="flex items-center gap-2">
                {icon}<span className="min-w-0 flex-1 truncate">{n}</span>
                <span className="shrink-0 text-muted-foreground">{note}</span>
              </li>
            )
          })}
        </ul>
      )}

      {p.phase === 'reading' && secs >= SLOW_AFTER_S && (
        <p className="mt-3 text-xs text-muted-foreground">
          Still working. Long or scanned PDFs can take up to a minute each: the app unlocks the file, reads every row,
          checks the balances add up and hides names before anything is stored.
        </p>
      )}
      {p.phase === 'sorting' && secs >= SLOW_AFTER_S && (
        <p className="mt-3 text-xs text-muted-foreground">Still working: asking the AI to label merchants the app doesn't know yet.</p>
      )}
    </div>
  )
}
