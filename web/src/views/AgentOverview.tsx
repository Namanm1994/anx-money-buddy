import { Sparkles } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ChartCard, type ChartSpec } from '@/components/ChartCard'
import { GuardBanner } from '@/components/GuardBanner'
import { LlmSawPanel } from '@/components/LlmSawPanel'
import { PlanLine } from '@/components/PlanLine'
import { Markdown } from '@/components/Markdown'
import type { ChatResult } from '@/lib/api'

/** D19: the agent's first turn after ingest. If it fails or hits a cap, the static dashboard below is the fallback. */
export function AgentOverview({ result, loading, error, onAsk }: {
  result: ChatResult | null; loading: boolean; error: string; onAsk: (q: string) => void
}) {
  if (loading) return <Card><CardContent className="pt-4 text-sm text-muted-foreground"><Sparkles className="mr-2 inline size-4 animate-pulse" />The agent is reviewing your statements…</CardContent></Card>
  if (error || !result) return error ? <p className="text-xs text-muted-foreground">AI overview unavailable ({error}); the dashboard below is computed directly.</p> : null
  if (result.status !== 'ok') {
    return (
      <div className="space-y-2">
        <GuardBanner blocked={result.blocked} />
        <p className="text-xs text-muted-foreground">AI overview unavailable ({result.notice || result.status}); the dashboard below is computed directly.</p>
      </div>
    )
  }
  return (
    <Card className="border-primary/30">
      <CardHeader><CardTitle className="flex items-center gap-2"><Sparkles className="size-4 text-primary" />What to do next</CardTitle></CardHeader>
      <CardContent className="space-y-3">
        <PlanLine plan={result.plan} />
        <Markdown text={result.answer} />
        {result.charts.length > 0 && <div className="grid gap-3 lg:grid-cols-2">{result.charts.map((c, i) => <ChartCard key={i} spec={c as ChartSpec} />)}</div>}
        {result.suggestions.length > 0 && (
          <div className="flex flex-wrap gap-2">{result.suggestions.map((q) => <Button key={q} size="sm" variant="outline" onClick={() => onAsk(q)}>{q}</Button>)}</div>
        )}
        <LlmSawPanel trace={result.trace} />
      </CardContent>
    </Card>
  )
}
