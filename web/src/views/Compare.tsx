import { useEffect, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { api, num, type Fact } from '@/lib/api'

/* eslint-disable @typescript-eslint/no-explicit-any */
/** V5: month vs month category increases/decreases from compare_periods. */
export function Compare({ version }: { version: number }) {
  const [months, setMonths] = useState<Fact[]>([])
  const [a, setA] = useState('')
  const [b, setB] = useState('')
  const [data, setData] = useState<any>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api.tool('list_data_coverage').then((c) => {
      const ms: Fact[] = c.months
      setMonths(ms)
      if (ms.length >= 2) { setA(ms[ms.length - 2].value); setB(ms[ms.length - 1].value) }
    })
  }, [version])
  useEffect(() => {
    if (!a || !b) return
    setError('')
    api.tool('compare_periods', { month_a: a, month_b: b }).then(setData).catch((e) => setError(e.message))
  }, [a, b, version])

  const rows = (data?.all_categories ?? []).filter((r: any) => num(r.change) !== 0)
    .map((r: any) => ({ category: r.category, change: num(r.change), display: r.change.display, pct: r.change_pct?.display }))
  const pick = (v: string, set: (s: string) => void) => (
    <select className="rounded-md border bg-card px-2 py-1 text-sm" value={v} onChange={(e) => set(e.target.value)}>
      {months.map((m) => <option key={m.value} value={m.value}>{m.display}</option>)}
    </select>
  )
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 text-sm">{pick(a, setA)}<span className="text-muted-foreground">vs</span>{pick(b, setB)}</div>
      {error && <p className="text-sm text-destructive">{error}</p>}
      {data && (
        <div className="grid gap-4 lg:grid-cols-[3fr_2fr]">
          <Card>
            <CardHeader><CardTitle>Change by category</CardTitle><CardDescription>{data.month_a} {data.total_a.display} → {data.month_b} {data.total_b.display} ({data.total_change.display}, {data.total_change_pct.display})</CardDescription></CardHeader>
            <CardContent style={{ height: Math.max(220, rows.length * 28 + 30) }}>
              <ResponsiveContainer>
                <BarChart data={rows} layout="vertical" margin={{ left: 8, right: 16 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" horizontal={false} />
                  <XAxis type="number" stroke="var(--muted-foreground)" fontSize={11} />
                  <YAxis type="category" dataKey="category" width={130} stroke="var(--muted-foreground)" fontSize={11} />
                  <ReferenceLine x={0} stroke="var(--muted-foreground)" />
                  <Tooltip contentStyle={{ background: 'var(--card)', border: '1px solid var(--border)', fontSize: 12 }} cursor={{ fill: 'var(--muted)' }}
                    formatter={(_v, _n, item: any) => [`${item.payload.display}${item.payload.pct ? ` (${item.payload.pct})` : ''}`, 'Change']} />
                  <Bar dataKey="change">{rows.map((r: any) => <Cell key={r.category} fill={r.change > 0 ? 'var(--chart-spend)' : 'var(--chart-income)'} />)}</Bar>
                </BarChart>
              </ResponsiveContainer>
            </CardContent>
          </Card>
          <div className="space-y-3">
            <Card>
              <CardHeader><CardTitle>Biggest increases</CardTitle></CardHeader>
              <CardContent className="space-y-1 text-sm">{data.biggest_increases.map((r: any) => <div key={r.category} className="flex"><span>{r.category}</span><span className="ml-auto tabular-nums text-destructive">+{r.change.display}</span></div>)}</CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>New merchants in {data.month_b}</CardTitle></CardHeader>
              <CardContent className="space-y-1 text-sm">{data.new_merchants.length ? data.new_merchants.map((m: any) => <div key={m.merchant} className="flex"><span>{m.merchant}</span><span className="ml-auto tabular-nums">{m.amount.display}</span></div>) : <span className="text-muted-foreground">None</span>}</CardContent>
            </Card>
          </div>
        </div>
      )}
    </div>
  )
}
