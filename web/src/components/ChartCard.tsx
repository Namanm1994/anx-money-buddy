import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'

export type ChartSpec = {
  kind: 'bar' | 'hbar' | 'line'; title: string; unit: string
  data: { fact_id: string; label: string; value: number; display: string }[]
}

const short = (v: number, unit: string) => {
  if (unit === 'percent') return `${v}%`
  if (unit !== 'money') return String(v)
  const a = Math.abs(v)
  return a >= 100000 ? `₹${(v / 100000).toFixed(1)}L` : a >= 1000 ? `₹${(v / 1000).toFixed(0)}k` : `₹${v}`
}
const tip = { background: 'var(--card)', border: '1px solid var(--border)', borderRadius: 8, fontSize: 12 }

/** A chart the agent asked for via render_chart. Values come from tool facts, never from the model. */
export function ChartCard({ spec }: { spec: ChartSpec }) {
  const fmt = (_v: unknown, _n: unknown, item: { payload?: { display: string } }) => [item.payload?.display ?? '', 'Value']
  const color = (v: number) => (v < 0 ? 'var(--chart-income)' : 'var(--chart-spend)')
  return (
    <Card>
      <CardHeader><CardTitle>{spec.title}</CardTitle></CardHeader>
      <CardContent style={{ height: spec.kind === 'hbar' ? Math.max(180, spec.data.length * 30 + 30) : 240 }}>
        <ResponsiveContainer>
          {spec.kind === 'line' ? (
            <LineChart data={spec.data}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
              <XAxis dataKey="label" stroke="var(--muted-foreground)" fontSize={11} />
              <YAxis tickFormatter={(v) => short(v, spec.unit)} stroke="var(--muted-foreground)" fontSize={11} width={52} />
              <Tooltip contentStyle={tip} formatter={fmt as never} />
              <Line dataKey="value" stroke="var(--primary)" strokeWidth={2} dot />
            </LineChart>
          ) : spec.kind === 'hbar' ? (
            <BarChart data={spec.data} layout="vertical" margin={{ left: 8, right: 16 }}>
              <XAxis type="number" tickFormatter={(v) => short(v, spec.unit)} stroke="var(--muted-foreground)" fontSize={11} />
              <YAxis type="category" dataKey="label" width={130} stroke="var(--muted-foreground)" fontSize={11} />
              <Tooltip contentStyle={tip} cursor={{ fill: 'var(--muted)' }} formatter={fmt as never} />
              <Bar dataKey="value" radius={[0, 3, 3, 0]} fill="var(--chart-spend)"
                shape={(p: any) => <rect x={Math.min(p.x, p.x + p.width)} y={p.y} width={Math.abs(p.width)} height={p.height} fill={color(p.payload.value)} rx={3} />} />
            </BarChart>
          ) : (
            <BarChart data={spec.data}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
              <XAxis dataKey="label" stroke="var(--muted-foreground)" fontSize={11} tickFormatter={(l: string) => l.replace(/ \d{4}$/, '')} />
              <YAxis tickFormatter={(v) => short(v, spec.unit)} stroke="var(--muted-foreground)" fontSize={11} width={52} />
              <Tooltip contentStyle={tip} cursor={{ fill: 'var(--muted)' }} formatter={fmt as never} />
              <Bar dataKey="value" fill="var(--chart-spend)" radius={[3, 3, 0, 0]} />
            </BarChart>
          )}
        </ResponsiveContainer>
      </CardContent>
    </Card>
  )
}
