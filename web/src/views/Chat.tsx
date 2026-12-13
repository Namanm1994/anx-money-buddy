import { useCallback, useRef, useState } from 'react'
import { Send, Wrench, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent } from '@/components/ui/card'
import { GuardBanner } from '@/components/GuardBanner'
import { LlmSawPanel } from '@/components/LlmSawPanel'
import { PlanLine } from '@/components/PlanLine'
import { Markdown } from '@/components/Markdown'
import { ChartCard, type ChartSpec } from '@/components/ChartCard'
import { api, type ChatResult } from '@/lib/api'
import { cn } from '@/lib/utils'

export const SUGGESTIONS = ['Where am I leaking money?', 'Which subscriptions overlap?', 'Why did spending jump in October?', 'If I invest 10000 a month for 15 years?']

type Turn = { q: string; r?: ChatResult; error?: string }

/** Conversation state, owned by App so it survives switching tabs and opening the landing page. */
export function useChat() {
  const [turns, setTurns] = useState<Turn[]>([])
  const [busy, setBusy] = useState(false)
  const busyRef = useRef(false)

  const ask = useCallback(async (q: string) => {
    if (!q.trim() || busyRef.current) return
    busyRef.current = true; setBusy(true)
    setTurns((t) => [...t, { q }])
    try {
      const r = await api.chat(q)
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, r } : x)))
    } catch (e) {
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, error: (e as Error).message } : x)))
    } finally { busyRef.current = false; setBusy(false) }
  }, [])

  const clear = useCallback(() => setTurns([]), [])
  return { turns, busy, ask, clear }
}

/** Single-line question box. Shows the suggested questions while focused and empty. */
export function AskBox({ onAsk, busy = false, placeholder = 'Ask about your spending…', className, suggestions = true }: {
  onAsk: (q: string) => void; busy?: boolean; placeholder?: string; className?: string; suggestions?: boolean
}) {
  const [input, setInput] = useState('')
  const [focused, setFocused] = useState(false)
  const submit = (q: string) => { if (!q.trim() || busy) return; onAsk(q.trim()); setInput('') }
  const showSuggestions = suggestions && focused && !input

  return (
    <div className={cn('relative', className)}>
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); submit(input) }}>
        <input className="h-9 min-w-0 flex-1 rounded-md border bg-card px-3 text-sm outline-none focus:ring-2 focus:ring-primary" placeholder={placeholder}
          value={input} maxLength={1000} onChange={(e) => setInput(e.target.value)}
          onFocus={() => setFocused(true)} onBlur={() => setTimeout(() => setFocused(false), 150)} aria-label="Ask a question" />
        <Button type="submit" size="sm" className="h-9" disabled={busy || !input.trim()} aria-label="Send"><Send className="size-4" /></Button>
      </form>
      {showSuggestions && (
        <div className="absolute right-0 left-0 z-20 mt-1 rounded-md border bg-card p-1 shadow-lg">
          {SUGGESTIONS.map((s) => (
            <button key={s} type="button" className="block w-full rounded px-3 py-1.5 text-left text-sm hover:bg-muted"
              onMouseDown={(e) => e.preventDefault()} onClick={() => { submit(s); setFocused(false) }}>{s}</button>
          ))}
        </div>
      )}
    </div>
  )
}

/** Answers panel shown under the top bar once a question has been asked. */
export function ChatTurns({ turns, onClose }: { turns: Turn[]; onClose: () => void }) {
  if (turns.length === 0) return null
  return (
    <Card className="mt-4">
      <CardContent className="space-y-4 pt-4">
        <div className="flex items-center justify-between">
          <span className="text-sm font-semibold">Answers</span>
          <Button variant="ghost" size="sm" onClick={onClose} aria-label="Close answers"><X className="size-4" />Clear</Button>
        </div>
        <div className="max-h-[60vh] space-y-4 overflow-y-auto pr-1">
        {turns.map((t, i) => (
          <div key={i} className="space-y-2">
            <div className="ml-auto w-fit max-w-[80%] rounded-lg bg-primary/15 px-3 py-2 text-sm">{t.q}</div>
            {!t.r && !t.error && <p className="text-sm text-muted-foreground">Thinking…</p>}
            {t.error && <p className="text-sm text-destructive">{t.error}</p>}
            {t.r && (
              <div className="space-y-3 rounded-lg border p-3">
                <GuardBanner blocked={t.r.blocked} />
                {!t.r.blocked && <PlanLine plan={t.r.plan} />}
                {!t.r.blocked && <Markdown text={t.r.answer} />}
                {t.r.charts?.length > 0 && <div className="grid gap-3 md:grid-cols-2">{t.r.charts.map((c, j) => <ChartCard key={j} spec={c as ChartSpec} />)}</div>}
                {t.r.notice && !t.r.blocked && <p className="text-xs text-warning">{t.r.notice}</p>}
                {t.r.steps.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
                    <Wrench className="size-3" />
                    {t.r.steps.map((s, j) => <Badge key={j} variant={s.ok ? 'muted' : 'destructive'}>round {s.round}: {s.tool}</Badge>)}
                    <span className="ml-1">· {t.r.counts.llm_calls} LLM calls · {t.r.counts.seconds}s</span>
                  </div>
                )}
                {t.r.facts_used.length > 0 && (
                  <details className="text-xs text-muted-foreground"><summary className="cursor-pointer">Sources for these numbers ({t.r.facts_used.length})</summary>
                    <ul className="mt-1 space-y-0.5">{t.r.facts_used.map((f) => <li key={f.id}><span className="font-mono">{f.id}</span> {f.label}: <span className="text-foreground">{f.display}</span></li>)}</ul>
                  </details>
                )}
                <LlmSawPanel trace={t.r.trace} />
              </div>
            )}
          </div>
        ))}
        </div>
        <p className="text-xs text-muted-foreground">Each question can use up to 3 tool rounds. Facts are re-checked every turn.</p>
      </CardContent>
    </Card>
  )
}
