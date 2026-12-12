import { useState } from 'react'
import { Sparkles } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { GuardBanner } from '@/components/GuardBanner'
import { LlmSawPanel } from '@/components/LlmSawPanel'
import { Markdown } from '@/components/Markdown'
import { api, type ReportResult } from '@/lib/api'

/** "Analyze" button -> generate_savings_report (the same tool the chat uses, D14). */
export function Report() {
  const [r, setR] = useState<ReportResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const run = async () => {
    setBusy(true); setError('')
    try { setR(await api.report()) } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <Button onClick={run} disabled={busy}><Sparkles className="size-4" />{busy ? 'Analyzing…' : 'Analyze my finances'}</Button>
        {r?.cached && <Badge variant="muted">cached: same data, same answer</Badge>}
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
      {r && (
        <>
          <GuardBanner blocked={r.blocked} />
          {r.notice && !r.blocked && <p className="text-xs text-warning">{r.notice}</p>}
          <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
            {r.opportunities.map((o) => (
              <Card key={o.title}>
                <CardHeader><CardTitle>{o.title}</CardTitle>{o.yearly_saving && <CardDescription>Potential saving <span className="font-semibold text-primary">{o.yearly_saving.display}</span> a year</CardDescription>}</CardHeader>
                <CardContent className="text-xs text-muted-foreground">{o.detail}</CardContent>
              </Card>
            ))}
          </div>
          <Card>
            <CardHeader><CardTitle>Savings report</CardTitle><CardDescription>Every number below was computed by code and inserted verbatim; the AI only wrote the words.</CardDescription></CardHeader>
            <CardContent><Markdown text={r.report} /></CardContent>
          </Card>
          <LlmSawPanel trace={r.trace} />
        </>
      )}
    </div>
  )
}
