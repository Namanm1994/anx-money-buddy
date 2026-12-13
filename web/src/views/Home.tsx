import { useEffect, useState, type ReactNode } from 'react'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { AlertTriangle, ArrowDownRight, ArrowUpRight, CalendarClock, CircleAlert, PiggyBank, Receipt, Repeat } from 'lucide-react'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { api, compactMoney, getActiveCurrency, num, setActiveCurrency, setCurrencySymbol, type Fact } from '@/lib/api'
import { CategoryPie, type PieSlice } from '@/components/CategoryPie'

/* eslint-disable @typescript-eslint/no-explicit-any */
const compact = compactMoney
const tooltipStyle = { background: 'var(--card)', border: '1px solid var(--border)', borderRadius: 8, fontSize: 12 }
const noPaise = (f?: Fact) => f?.display.replace(/\.00$/, '') ?? '–'

/** One action card: a figure, a one-line "what it means", optional status badge (icon + label, never colour alone). */
function ActionTile({ icon, label, value, sub, badge }: { icon: ReactNode; label: string; value: string; sub?: ReactNode; badge?: ReactNode }) {
  return (
    <Card>
      <CardHeader className="pb-1">
        <CardDescription className="flex items-center gap-1.5">{icon}{label}<span className="ml-auto">{badge}</span></CardDescription>
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-semibold tabular-nums">{value}</div>
        {sub && <div className="mt-1 text-xs text-muted-foreground">{sub}</div>}
      </CardContent>
    </Card>
  )
}

function DueBadge({ status, days }: { status?: string; days?: Fact }) {
  if (!status) return null
  if (status === 'overdue') return <Badge variant="destructive"><CircleAlert className="mr-1 size-3" />overdue</Badge>
  if (status === 'soon') return <Badge variant="warning"><CalendarClock className="mr-1 size-3" />in {days?.display} days</Badge>
  return <Badge variant="muted">in {days?.display} days</Badge>
}

export function Home({ version, top }: { version: number; top?: ReactNode }) {
  const [home, setHome] = useState<any>(null)
  const [coverage, setCoverage] = useState<any>(null)
  const [period, setPeriod] = useState('all')
  const [pie, setPie] = useState<any>(null)
  const [colorOrder, setColorOrder] = useState<string[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [drill, setDrill] = useState<{ category: string; data: any } | null>(null)
  const [currency, setCurrency] = useState<string | null>(getActiveCurrency())

  useEffect(() => {
    setActiveCurrency(currency)
    api.home().then((h: any) => { setCurrencySymbol(h?.currency?.symbol); setHome(h) })
    api.tool('list_data_coverage').then(setCoverage)
    // stable colour order: the all-months ranking, so a category keeps its colour when the period changes
    api.categoryPie('all').then((p: any) => setColorOrder(p.slices.map((s: PieSlice) => s.category).filter((c: string) => c !== 'Other')))
  }, [version, currency])
  useEffect(() => {
    api.categoryPie(period).then(setPie)
    setDrill(null); setSelected(null)
  }, [period, version, currency])

  const onSlice = async (s: PieSlice) => {
    setSelected(s.category)
    if (s.category === 'Other') { setDrill(null); return }
    const data = await api.tool('get_transactions', { category: s.category, month: period === 'all' ? undefined : period, limit: 50 })
    setDrill({ category: s.category, data })
    setTimeout(() => document.getElementById('drill')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 50)
  }

  if (!home || home.empty) return <p className="text-sm text-muted-foreground">Loading your check-up…</p>
  const h = home.headline, card = home.card_dues?.[0], subs = home.subscriptions, fees = home.fees, cushion = home.cushion
  const months: Fact[] = coverage?.months ?? []
  const flowRows = home.cash_flow.map((m: any) => ({
    month: m.month.display.replace(/ \d{4}$/, ''), 'Money in': num(m.in), 'Money out': num(m.out),
    _d: { 'Money in': m.in.display, 'Money out': m.out.display },
  }))
  const cushionPct = cushion ? Math.min(100, (Number(cushion.months.value) / cushion.target_months) * 100) : 0

  return (
    <div className="space-y-4">
      {coverage?.warnings?.map((w: string, i: number) => (
        <div key={i} className="flex items-center gap-2 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-warning"><AlertTriangle className="size-4" />{w}</div>
      ))}

      {home.currencies?.length > 1 && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-xs">
          <span className="text-muted-foreground">Showing</span>
          {home.currencies.map((c: string) => (
            <button key={c} type="button" aria-pressed={home.currency.code === c}
              className={`rounded-md border px-2 py-0.5 ${home.currency.code === c ? 'bg-primary text-primary-foreground' : 'bg-card'}`}
              onClick={() => setCurrency(c)}>{c} accounts</button>
          ))}
          <span className="text-muted-foreground">{home.currency_note}</span>
        </div>
      )}

      {/* headline: am I OK? */}
      <div>
        <p className="text-sm text-muted-foreground">{h.month.display} check-up</p>
        <h2 className="text-xl font-semibold leading-snug">
          {h.overspent
            ? <>You spent <span className="tabular-nums text-destructive">{noPaise(h.overspent)}</span> more than you earned</>
            : <>You kept <span className="tabular-nums text-primary">{noPaise(h.left_after_spending)}</span> after spending</>}
          {h.vs_usual && h.vs_usual_direction !== 'same' && (
            <>, and spent <span className="tabular-nums">{noPaise(h.vs_usual)}</span> {h.vs_usual_direction === 'up' ? 'more' : 'less'} than a usual month</>
          )}.
        </h2>
      </div>

      {/* what should I do: saved (kept) + three action cards */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {home.saved.overspent ? (
          <ActionTile icon={<PiggyBank className="size-4" />} label="Spent more than earned" value={noPaise(home.saved.overspent)}
            sub={<>{noPaise(home.saved.spend)} spent vs {noPaise(home.saved.income)} income · {noPaise(home.saved.invested)} invested (not counted as spending)</>} />
        ) : (
          <ActionTile icon={<PiggyBank className="size-4" />} label="Saved" value={noPaise(home.saved.saved)}
            sub={<>{home.saved.savings_rate.display} of income · {noPaise(home.saved.invested)} invested</>} />
        )}
        {card ? (
          <ActionTile icon={<CalendarClock className="size-4" />} label={`Card bill ${card.account_id}`} value={noPaise(card.total_due)}
            badge={<DueBadge status={card.status} days={card.days_left} />}
            sub={<>Due {card.due_date?.display ?? '–'}{card.min_due && <> · minimum {noPaise(card.min_due)}: pay in full to avoid interest</>}</>} />
        ) : <ActionTile icon={<CalendarClock className="size-4" />} label="Card bills" value="–" sub="No card statement loaded" />}
        <ActionTile icon={<Receipt className="size-4" />} label="Fees and interest" value={noPaise(fees.total)}
          badge={Number(fees.total.value) > 0 ? <Badge variant="warning"><CircleAlert className="mr-1 size-3" />avoidable</Badge> : undefined}
          sub={fees.items.length ? <>over {fees.months.display} months · {fees.items.map((i: any) => i.name).filter((n: string, k: number, a: string[]) => a.indexOf(n) === k).join(', ')}</> : 'None found'} />
        <ActionTile icon={<Repeat className="size-4" />} label="Subscriptions" value={`${noPaise(subs.total_monthly)}/mo`}
          sub={<>{subs.count.display} services · {noPaise(subs.total_yearly)} a year
            {subs.price_rises.map((p: any) => <div key={p.name} className="text-warning">{p.name} went up {noPaise(p.from)} → {noPaise(p.to)}</div>)}</>} />
      </div>

      {/* top 3 changes vs a usual month */}
      {home.changes.length > 0 && (
        <Card>
          <CardHeader className="pb-2"><CardTitle className="text-base">What changed in {h.month.display}</CardTitle>
            <CardDescription>Compared with your usual month (the median of the previous three).</CardDescription></CardHeader>
          <CardContent className="grid gap-2 sm:grid-cols-3">
            {home.changes.map((c: any) => (
              <div key={c.category} className="flex items-start gap-2 rounded-md border px-3 py-2">
                {c.direction === 'up' ? <ArrowUpRight className="mt-0.5 size-4 text-destructive" /> : <ArrowDownRight className="mt-0.5 size-4 text-primary" />}
                <div className="text-sm">
                  <div className="font-medium">{c.category}</div>
                  <div className="tabular-nums text-muted-foreground">{noPaise(c.change)} {c.direction === 'up' ? 'more' : 'less'} · usual {noPaise(c.usual)}</div>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {top}

      <CategoryPie slices={pie?.slices ?? []} total={pie?.total_spend} order={colorOrder} selected={selected} onSelect={onSlice}
        controls={
          <select aria-label="Period" className="rounded-md border bg-card px-2 py-1 text-xs" value={period} onChange={(e) => setPeriod(e.target.value)}>
            <option value="all">All months</option>
            {months.map((m) => <option key={m.value} value={m.value}>{m.display}</option>)}
          </select>
        } />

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

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader><CardTitle className="text-base">Money in vs money out</CardTitle>
            <CardDescription>Card bill payments are not counted again: the card purchases already are.</CardDescription></CardHeader>
          <CardContent className="h-64">
            <ResponsiveContainer>
              <BarChart data={flowRows} barGap={2}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                <XAxis dataKey="month" stroke="var(--muted-foreground)" fontSize={12} />
                <YAxis tickFormatter={compact} stroke="var(--muted-foreground)" fontSize={11} width={52} />
                <Tooltip contentStyle={tooltipStyle} cursor={{ fill: 'var(--muted)' }} itemStyle={{ color: 'var(--card-foreground)' }}
                  formatter={(_v, name, item: any) => [item.payload._d[name as string], name]} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="Money in" fill="var(--chart-income)" radius={[4, 4, 0, 0]} />
                <Bar dataKey="Money out" fill="var(--chart-spend)" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle className="text-base">Emergency cushion</CardTitle>
            <CardDescription>How many months of spending your savings balance covers.</CardDescription></CardHeader>
          <CardContent>
            {cushion ? (
              <>
                <div className="text-3xl font-semibold tabular-nums">{cushion.months.display}</div>
                <div className="mt-3 h-2.5 w-full rounded-full bg-muted" role="meter" aria-valuemin={0} aria-valuemax={cushion.target_months} aria-valuenow={Number(cushion.months.value)}>
                  <div className="h-2.5 rounded-full bg-primary" style={{ width: `${cushionPct}%` }} />
                </div>
                <div className="mt-1 flex justify-between text-xs text-muted-foreground"><span>0</span><span>goal: {cushion.target_months} months</span></div>
                <p className="mt-3 text-xs text-muted-foreground">{noPaise(cushion.balance)} in savings ÷ {noPaise(cushion.avg_monthly_spend)} average monthly spend.</p>
              </>
            ) : <p className="text-sm text-muted-foreground">Needs a savings account statement.</p>}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
