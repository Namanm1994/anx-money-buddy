import { useState } from 'react'
import { ChevronRight, ShieldAlert, Eye } from 'lucide-react'
import type { TraceEntry } from '@/lib/api'
import { cn } from '@/lib/utils'

/** "What the LLM saw" (D17): every LLM call of the current turn, collapsed, one line each, expandable. */
export function LlmSawPanel({ trace }: { trace: TraceEntry[] }) {
  const [open, setOpen] = useState(false)
  if (!trace.length) return null
  return (
    <div className="rounded-md border border-dashed text-xs">
      <button className="flex w-full items-center gap-2 px-3 py-2 text-muted-foreground hover:text-foreground" onClick={() => setOpen(!open)}>
        <Eye className="size-3.5" /> What the LLM saw ({trace.length} call{trace.length > 1 ? 's' : ''})
        <ChevronRight className={cn('ml-auto size-3.5 transition-transform', open && 'rotate-90')} />
      </button>
      {open && (
        <ol className="space-y-1 px-3 pb-3">
          {trace.map((t, i) => <TraceRow key={i} n={i + 1} t={t} />)}
        </ol>
      )}
    </div>
  )
}

function TraceRow({ n, t }: { n: number; t: TraceEntry }) {
  const [open, setOpen] = useState(false)
  const blocked = t.status === 'blocked'
  return (
    <li className={cn('rounded border', blocked ? 'border-destructive/50 bg-destructive/10' : 'border-border')}>
      <button className="flex w-full items-start gap-2 px-2 py-1.5 text-left" onClick={() => !blocked && setOpen(!open)}>
        {blocked ? <ShieldAlert className="mt-0.5 size-3.5 shrink-0 text-destructive" /> : <span className="text-muted-foreground">{n}.</span>}
        <span className={cn('font-mono', blocked && 'text-destructive')}>{t.summary}</span>
        {!blocked && <span className="ml-auto shrink-0 text-muted-foreground">{t.model ? `${t.model} · ` : ''}{t.ms} ms</span>}
      </button>
      {open && (
        <div className="grid gap-2 border-t p-2 md:grid-cols-2">
          <div><div className="mb-1 font-semibold">Sent (redacted)</div><pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded bg-muted p-2">{JSON.stringify(t.request, null, 2)}</pre></div>
          <div><div className="mb-1 font-semibold">Came back</div><pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded bg-muted p-2">{JSON.stringify(t.response, null, 2)}</pre></div>
        </div>
      )}
    </li>
  )
}
