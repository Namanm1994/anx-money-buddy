import { useEffect, useState } from 'react'
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { api, num } from '@/lib/api'

/* eslint-disable @typescript-eslint/no-explicit-any */
/** V4: recurring payments with monthly cost, overlaps highlighted. */
export function Subscriptions({ version }: { version: number }) {
  const [data, setData] = useState<any>(null)
  useEffect(() => { api.tool('find_subscriptions').then(setData) }, [version])
  if (!data) return null
  const rows = data.subscriptions.map((s: any) => ({ name: s.name, cost: num(s.monthly_cost), display: s.monthly_cost.display, overlap: s.in_overlap, freq: s.frequency }))
  return (
    <div className="grid gap-4 lg:grid-cols-[3fr_2fr]">
      <Card>
        <CardHeader><CardTitle>Recurring payments</CardTitle><CardDescription>{data.total_monthly.display} a month, {data.total_yearly.display} a year. Overlapping services in red.</CardDescription></CardHeader>
        <CardContent style={{ height: Math.max(220, rows.length * 30 + 20) }}>
          <ResponsiveContainer>
            <BarChart data={rows} layout="vertical" margin={{ left: 8, right: 16 }}>
              <XAxis type="number" stroke="var(--muted-foreground)" fontSize={11} scale="sqrt" domain={[0, 'auto']} />
              <YAxis type="category" dataKey="name" width={120} stroke="var(--muted-foreground)" fontSize={11} />
              <Tooltip contentStyle={{ background: 'var(--card)', border: '1px solid var(--border)', fontSize: 12 }} cursor={{ fill: 'var(--muted)' }}
                formatter={(_v, _n, item: any) => [`${item.payload.display} per month (${item.payload.freq})`, 'Cost']} />
              <Bar dataKey="cost" radius={[0, 3, 3, 0]}>
                {rows.map((r: any) => <Cell key={r.name} fill={r.overlap ? 'var(--destructive)' : 'var(--chart-liability)'} />)}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </CardContent>
      </Card>
      <div className="space-y-3">
        {data.overlaps.length === 0 && <Card><CardContent className="pt-4 text-sm text-muted-foreground">No overlapping services found.</CardContent></Card>}
        {data.overlaps.map((o: any) => (
          <Card key={o.group} className="border-destructive/40">
            <CardHeader><CardTitle>{o.group}: {o.services.length} services</CardTitle><CardDescription>{o.services.join(', ')}</CardDescription></CardHeader>
            <CardContent className="space-y-1 text-sm">
              <div>Together: <span className="font-semibold">{o.monthly_cost.display}</span> a month</div>
              <div>Keep one, save <span className="font-semibold text-primary">{o.yearly_saving_if_keep_one.display}</span> a year</div>
            </CardContent>
          </Card>
        ))}
        <Card>
          <CardHeader><CardTitle>All recurring</CardTitle></CardHeader>
          <CardContent className="space-y-1 text-xs">
            {data.subscriptions.map((s: any) => (
              <div key={s.name} className="flex items-center gap-2">
                <span>{s.name}</span><Badge variant="muted">{s.frequency}</Badge>{s.in_overlap && <Badge variant="destructive">overlap</Badge>}
                <span className="ml-auto tabular-nums">{s.monthly_cost.display}/mo</span>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
