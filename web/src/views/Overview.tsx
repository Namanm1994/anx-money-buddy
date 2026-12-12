import { useEffect, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { AlertTriangle } from 'lucide-react'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { api, num, type Fact } from '@/lib/api'
import { StatementsCard } from './Statements'
import { CategoryPie, type PieSlice } from '@/components/CategoryPie'
import type { ReactNode } from 'react'

/* eslint-disable @typescript-eslint/no-explicit-any */
const compact = (v: number) => (Math.abs(v) >= 100000 ? `₹${(v / 100000).toFixed(1)}L` : Math.abs(v) >= 1000 ? `₹${(v / 1000).toFixed(0)}k` : `₹${v}`)
const tooltipStyle = { background: 'var(--card)', border: '1px solid var(--border)', borderRadius: 8, fontSize: 12 }

function Tile({ label, fact, hint }: { label: string; fact?: Fact; hint?: string }) {
  return (
    <Card>
      <CardHeader className="pb-1"><CardDescription>{label}</CardDescription></CardHeader>
      <CardContent><div className="text-2xl font-semibold tabular-nums">{fact?.display ?? '–'}</div>{hint && <p className="mt-1 text-xs text-muted-foreground">{hint}</p>}</CardContent>
    </Card>
  )
}

export function Overview({ version, top }: { version: number; top?: ReactNode }) {
  const [period, setPeriod] = useState('all')
  const [coverage, setCoverage] = useState<any>(null)
  const [flow, setFlow] = useState<any>(null)
  const [spend, setSpend] = useState<any>(null)
  const [drill, setDrill] = useState<{ category: string; data: any } | null>(null)
  const [pie, setPie] = useState<any>(null)
  const [colorOrder, setColorOrder] = useState<string[]>([])
  const [selected, setSelected] = useState<string | null>(null)

  useEffect(() => {
    api.tool('list_data_coverage').then(setCoverage)
    // stable colour order: the all-months ranking, so a category keeps its colour when the period changes
    api.categoryPie('all').then((p: any) => setColorOrder(p.slices.map((s: PieSlice) => s.category).filter((c: string) => c !== 'Other')))
  }, [version])
  useEffect(() => {
    api.tool('get_cash_flow', { period }).then(setFlow)
    api.tool('get_spend_summary', { period }).then(setSpend)
    api.categoryPie(period).then(setPie)
    setDrill(null)
    setSelected(null)
  }, [period, version])

  const onSlice = (s: PieSlice) => {
    setSelected(s.category)
    if (s.category === 'Other') setDrill(null)
    else openDrill(s.category)
  }

  const openDrill = async (category: string) => {
    const data = await api.tool('get_transactions', { category, month: period === 'all' ? undefined : period, limit: 50 })
    setDrill({ category, data })
    setTimeout(() => document.getElementById('drill')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 50)
  }

  const months: Fact[] = coverage?.months ?? []
  const flowRows = (flow?.by_month ?? []).map((m: any) => ({
    month: m.month.display.replace(/ \d{4}$/, ''), Income: num(m.income), Spending: num(m.spend),
    'Card bills paid': num(m.liabilities_paid), Invested: num(m.invested),
    _d: { Income: m.income.display, Spending: m.spend.display, 'Card bills paid': m.liabilities_paid.display, Invested: m.invested.display },
  }))
  const catRows = (spend?.categories ?? []).map((c: any) => ({ category: c.category, amount: num(c.amount), display: c.amount.display, share: c.share.display }))

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm text-muted-foreground">Period</span>
        <select className="rounded-md border bg-card px-2 py-1 text-sm" value={period} onChange={(e) => setPeriod(e.target.value)}>
          <option value="all">All months</option>
          {months.map((m) => <option key={m.value} value={m.value}>{m.display}</option>)}
        </select>
        {coverage?.incomplete_months?.length > 0 && <Badge variant="warning">incomplete: {coverage.incomplete_months.join(', ')}</Badge>}
      </div>
      {coverage?.warnings?.map((w: string, i: number) => (
        <div key={i} className="flex items-center gap-2 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-warning"><AlertTriangle className="size-4" />{w}</div>
      ))}

      {/* V1 */}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile label="Income" fact={flow?.income} />
        <Tile label="Spending" fact={flow?.spend} hint="Card bills are not counted twice" />
        <Tile label="Saved" fact={flow?.saved} />
        <Tile label="Savings rate" fact={flow?.savings_rate} />
      </div>

      {top}

      <CategoryPie slices={pie?.slices ?? []} total={pie?.total_spend} order={colorOrder} selected={selected} onSelect={onSlice} />

      <div className="grid gap-4 lg:grid-cols-2">
        {/* V3 */}
        <Card>
          <CardHeader><CardTitle>Monthly cash flow</CardTitle><CardDescription>Card bill payments are liabilities paid, not spending: the card purchases are already counted.</CardDescription></CardHeader>
          <CardContent className="h-72">
            <ResponsiveContainer>
              <BarChart data={flowRows}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                <XAxis dataKey="month" stroke="var(--muted-foreground)" fontSize={12} />
                <YAxis tickFormatter={compact} stroke="var(--muted-foreground)" fontSize={11} width={52} />
                <Tooltip contentStyle={tooltipStyle} cursor={{ fill: 'var(--muted)' }} formatter={(_v, name, item: any) => [item.payload._d[name as string], name]} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="Income" fill="var(--chart-income)" radius={[3, 3, 0, 0]} />
                <Bar dataKey="Spending" fill="var(--chart-spend)" radius={[3, 3, 0, 0]} />
                <Bar dataKey="Card bills paid" fill="var(--chart-liability)" radius={[3, 3, 0, 0]} />
                <Bar dataKey="Invested" fill="var(--chart-invest)" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        {/* V2 */}
        <Card>
          <CardHeader><CardTitle>Spending by category</CardTitle><CardDescription>Click a bar to see its transactions. Total {spend?.total_spend?.display}.</CardDescription></CardHeader>
          <CardContent style={{ height: Math.max(240, catRows.length * 28 + 20) }}>
            <ResponsiveContainer>
              <BarChart data={catRows} layout="vertical" margin={{ left: 8, right: 16 }}>
                <XAxis type="number" tickFormatter={compact} stroke="var(--muted-foreground)" fontSize={11} />
                <YAxis type="category" dataKey="category" width={130} stroke="var(--muted-foreground)" fontSize={11} />
                <Tooltip contentStyle={tooltipStyle} cursor={{ fill: 'var(--muted)' }} formatter={(_v, _n, item: any) => [`${item.payload.display} (${item.payload.share})`, 'Spent']} />
                <Bar dataKey="amount" fill="var(--chart-spend)" radius={[0, 3, 3, 0]} className="cursor-pointer" onClick={(d: any) => openDrill(d.category ?? d.payload?.category)} />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>
      </div>

      {drill && (
        <Card id="drill">
          <CardHeader><CardTitle>{drill.category}: {drill.data.matched.display} transactions, {drill.data.total.display}</CardTitle><CardDescription>Descriptions are redacted. {drill.data.truncated ? 'Showing the 50 largest.' : ''}</CardDescription></CardHeader>
          <CardContent>
            <table className="w-full text-xs">
              <thead className="text-muted-foreground"><tr><th className="text-left">Date</th><th className="text-left">Account</th><th className="text-left">Description</th><th className="text-right">Amount</th></tr></thead>
              <tbody>
                {drill.data.transactions.map((t: any) => (
                  <tr key={t.id} className="border-t">
                    <td className="py-1">{t.date}</td><td className="font-mono">{t.account_id}</td>
                    <td className="font-mono">{t.description}{t.ai_suggested && <Badge variant="muted" className="ml-2">AI-suggested</Badge>}</td>
                    <td className={`text-right tabular-nums ${t.direction === 'credit' ? 'text-primary' : ''}`}>{t.direction === 'credit' ? '−' : ''}{t.amount.display}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}
      <StatementsCard version={version} />
    </div>
  )
}
