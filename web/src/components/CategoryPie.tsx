import { useState, type ReactNode } from 'react'
import { Bar, BarChart, Cell, Pie, PieChart, ResponsiveContainer, Sector, Tooltip, XAxis, YAxis } from 'recharts'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import type { Fact } from '@/lib/api'
import { num } from '@/lib/api'

/* eslint-disable @typescript-eslint/no-explicit-any */
export type PieSlice = { category: string; amount: Fact; share: Fact; members: string[] }

// Categorical palette, dark-surface steps (validated: CVD adjacent ΔE ≥ 10, contrast ≥ 3:1 on the card).
const SERIES = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263']
const OTHER = '#6b7280'
const RAD = Math.PI / 180
const tooltipStyle = { background: 'var(--card)', border: '1px solid var(--border)', borderRadius: 8, fontSize: 12 }

/** Color follows the category, not its rank: `order` is a stable category order (all-months ranking). */
export function colorFor(category: string, order: string[]): string {
  if (category === 'Other') return OTHER
  const i = order.indexOf(category)
  return i >= 0 && i < SERIES.length ? SERIES[i] : OTHER
}

function inLabel({ cx, cy, midAngle, innerRadius, outerRadius, payload, index, explodedIndex }: any) {
  const share = num(payload.share)
  if (share < 4) return null // too thin for a label; the legend still names it
  const r = innerRadius + (outerRadius - innerRadius) * 0.62
  const push = index === explodedIndex ? 10 : 0
  const x = cx + (r + push) * Math.cos(-midAngle * RAD)
  const y = cy + (r + push) * Math.sin(-midAngle * RAD)
  return <text x={x} y={y} fill="#ffffff" textAnchor="middle" dominantBaseline="central" fontSize={12} fontWeight={600}>{payload.share.display}</text>
}

function sliceShape(explodedIndex: number) {
  return (props: any) => {
    const { cx, cy, midAngle, index } = props
    const push = index === explodedIndex ? 10 : 0
    return (
      <Sector {...props} cx={cx + push * Math.cos(-midAngle * RAD)} cy={cy + push * Math.sin(-midAngle * RAD)}
        stroke="var(--card)" strokeWidth={2} className="cursor-pointer" />
    )
  }
}

/** Spending by category as a pie (Naman, Dec 12): top 6 + Other, exact shares from the server
 * (sum to 100%), the selected (or largest) slice pulled out, legend with ₹ amounts. Click = transactions. */
const compact = (v: number) => (Math.abs(v) >= 100000 ? `₹${(v / 100000).toFixed(1)}L` : Math.abs(v) >= 1000 ? `₹${(v / 1000).toFixed(0)}k` : `₹${v}`)

/** Pie / bar radio toggle (Naman, Dec 12: keep the pie, allow switching to bars). */
function ViewToggle({ value, onChange }: { value: 'pie' | 'bar'; onChange: (v: 'pie' | 'bar') => void }) {
  return (
    <div role="radiogroup" aria-label="Chart type" className="flex gap-3 text-xs">
      {(['pie', 'bar'] as const).map((v) => (
        <label key={v} className="flex cursor-pointer items-center gap-1.5">
          <input type="radio" name="cat-view" value={v} checked={value === v} onChange={() => onChange(v)} className="accent-[var(--primary)]" />
          {v === 'pie' ? 'Pie' : 'Bar'}
        </label>
      ))}
    </div>
  )
}

export function CategoryPie({ slices, total, order, selected, onSelect, controls }: {
  slices: PieSlice[]; total?: Fact; order: string[]; selected: string | null; onSelect: (s: PieSlice) => void; controls?: ReactNode
}) {
  const [view, setView] = useState<'pie' | 'bar'>('pie')
  if (!slices.length) return null
  const data = slices.map((s) => ({ ...s, value: num(s.amount) }))
  const sel = data.findIndex((d) => d.category === selected)
  const exploded = sel >= 0 ? sel : 0
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start gap-3">
        <div className="mr-auto">
          <CardTitle>Spending by category</CardTitle>
          <CardDescription>Share of total spending{total ? ` (${total.display})` : ''}. Click a {view === 'pie' ? 'slice' : 'bar'} to see its transactions.</CardDescription>
        </div>
        {controls}
        <ViewToggle value={view} onChange={setView} />
      </CardHeader>
      <CardContent className="grid items-center gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="h-72">
          <ResponsiveContainer>
            {view === 'bar' ? (
              <BarChart data={data} layout="vertical" margin={{ left: 4, right: 16 }}>
                <XAxis type="number" tickFormatter={compact} stroke="var(--muted-foreground)" fontSize={11} />
                <YAxis type="category" dataKey="category" width={120} stroke="var(--muted-foreground)" fontSize={11} />
                <Tooltip contentStyle={tooltipStyle} cursor={{ fill: 'var(--muted)' }} itemStyle={{ color: 'var(--card-foreground)' }}
                  formatter={(_v, _n, item: any) => [`${item.payload.amount.display} (${item.payload.share.display})`, item.payload.category]} />
                <Bar dataKey="value" radius={[0, 4, 4, 0]} className="cursor-pointer" isAnimationActive={false}
                  onClick={(_d: any, i: number) => onSelect(slices[i])}>
                  {data.map((d) => <Cell key={d.category} fill={colorFor(d.category, order)} />)}
                </Bar>
              </BarChart>
            ) : (
            <PieChart>
              <Pie data={data} dataKey="value" nameKey="category" cx="50%" cy="50%" outerRadius="82%" startAngle={90} endAngle={-270}
                isAnimationActive={false} labelLine={false} label={(p: any) => inLabel({ ...p, explodedIndex: exploded })}
                shape={sliceShape(exploded)} onClick={(_d: any, i: number) => onSelect(slices[i])}>
                {data.map((d) => <Cell key={d.category} fill={colorFor(d.category, order)} />)}
              </Pie>
              <Tooltip contentStyle={tooltipStyle} itemStyle={{ color: 'var(--card-foreground)' }}
                formatter={(_v, _n, item: any) => [`${item.payload.amount.display} (${item.payload.share.display})`, item.payload.category]} />
            </PieChart>
            )}
          </ResponsiveContainer>
        </div>
        <ul className="space-y-1.5 text-sm">
          {data.map((d, i) => (
            <li key={d.category}>
              <button onClick={() => onSelect(slices[i])}
                className={`flex w-full items-center gap-2 rounded px-2 py-1 text-left hover:bg-muted ${i === exploded ? 'bg-muted/60' : ''}`}>
                <span className="size-3 shrink-0 rounded-sm" style={{ background: colorFor(d.category, order) }} />
                <span className="truncate">{d.category}</span>
                <span className="ml-auto tabular-nums text-muted-foreground">{d.share.display}</span>
                <span className="w-28 text-right tabular-nums">{d.amount.display}</span>
              </button>
              {d.category === 'Other' && i === sel && (
                <div className="mt-1 flex flex-wrap gap-1 pl-7 text-xs text-muted-foreground">
                  {d.members.map((m) => (
                    <button key={m} className="rounded border px-1.5 py-0.5 hover:text-foreground"
                      onClick={() => onSelect({ category: m, amount: d.amount, share: d.share, members: [m] })}>{m}</button>
                  ))}
                </div>
              )}
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}
