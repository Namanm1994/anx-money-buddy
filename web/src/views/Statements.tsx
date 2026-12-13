import { useEffect, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { api, type IngestResult } from '@/lib/api'

export function IngestResults({ results }: { results: IngestResult[] }) {
  return (
    <ul className="space-y-1 text-sm">
      {results.map((r, i) => (
        <li key={i} className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-xs">{r.name ?? r.file_id}</span>
          {r.status === 'added' && <Badge>added · {r.transactions} rows</Badge>}
          {r.status === 'duplicate' && <Badge variant="muted">already loaded</Badge>}
          {r.status === 'error' && <Badge variant="destructive">{r.error}</Badge>}
          {r.reconciled === false && <Badge variant="destructive">does not reconcile (gap {r.gap})</Badge>}
          {r.warnings?.map((w, j) => <span key={j} className="text-xs text-warning">{w}</span>)}
        </li>
      ))}
    </ul>
  )
}

/** Reconciliation badges per statement (D3: unverified files stay in totals with a red badge). */
export function StatementsCard({ version }: { version: number }) {
  const [rows, setRows] = useState<Record<string, string | number | boolean | null>[]>([])
  useEffect(() => { api.statements().then((r) => setRows(r.statements)) }, [version])
  return (
    <Card>
      <CardHeader><CardTitle>Statements loaded</CardTitle></CardHeader>
      <CardContent>
        <table className="w-full text-xs">
          <thead className="text-muted-foreground"><tr><th className="text-left">Account</th><th className="text-left">Period</th><th className="text-left">Currency</th><th className="text-right">Rows</th><th className="text-right">Check</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={String(r.file_id)} className="border-t">
                <td className="py-1 font-mono">{String(r.account_id)}</td>
                <td>{String(r.period_start)} → {String(r.period_end)}</td>
                <td>{String(r.currency ?? 'INR')}</td>
                <td className="text-right">{String(r.txn_count)}</td>
                <td className="text-right">
                  {r.reconciled === true && <Badge>reconciled</Badge>}
                  {r.reconciled === false && <Badge variant="destructive">gap {String(r.gap)}</Badge>}
                  {r.reconciled === null && <Badge variant="muted">no balances</Badge>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  )
}
