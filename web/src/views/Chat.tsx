import { useEffect, useRef, useState } from 'react'
import { Send, Wrench } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent } from '@/components/ui/card'
import { GuardBanner } from '@/components/GuardBanner'
import { LlmSawPanel } from '@/components/LlmSawPanel'
import { PlanLine } from '@/components/PlanLine'
import { Markdown } from '@/components/Markdown'
import { ChartCard, type ChartSpec } from '@/components/ChartCard'
import { api, type ChatResult } from '@/lib/api'

const SUGGESTIONS = ['Where am I leaking money?', 'Which subscriptions overlap?', 'Why did spending jump in October?', 'If I invest 10000 a month for 15 years?']

type Turn = { q: string; r?: ChatResult; error?: string }

export function Chat({ initial, onConsumed }: { initial?: string; onConsumed?: () => void }) {
  const [turns, setTurns] = useState<Turn[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)

  const asked = useRef<string | null>(null)
  useEffect(() => {
    if (initial && asked.current !== initial) { asked.current = initial; onConsumed?.(); ask(initial) }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initial])

  const ask = async (q: string) => {
    if (!q.trim() || busy) return
    setBusy(true); setInput('')
    setTurns((t) => [...t, { q }])
    try {
      const r = await api.chat(q)
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, r } : x)))
    } catch (e) {
      setTurns((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, error: (e as Error).message } : x)))
    } finally { setBusy(false) }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-4">
      {turns.length === 0 && (
        <div className="flex flex-wrap gap-2">{SUGGESTIONS.map((s) => <Button key={s} variant="outline" size="sm" onClick={() => ask(s)}>{s}</Button>)}</div>
      )}
      {turns.map((t, i) => (
        <div key={i} className="space-y-2">
          <div className="ml-auto w-fit max-w-[80%] rounded-lg bg-primary/15 px-3 py-2 text-sm">{t.q}</div>
          {!t.r && !t.error && <p className="text-sm text-muted-foreground">Thinking…</p>}
          {t.error && <p className="text-sm text-destructive">{t.error}</p>}
          {t.r && (
            <Card>
              <CardContent className="space-y-3 pt-4">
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
              </CardContent>
            </Card>
          )}
        </div>
      ))}
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); ask(input) }}>
        <input className="flex-1 rounded-md border bg-card px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-primary" placeholder="Ask about your spending…"
          value={input} maxLength={1000} onChange={(e) => setInput(e.target.value)} />
        <Button type="submit" disabled={busy || !input.trim()}><Send className="size-4" /></Button>
      </form>
      <p className="text-xs text-muted-foreground">Each question can use up to 3 tool rounds. Facts are re-checked every turn.</p>
    </div>
  )
}
