import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { api, type IngestResult } from '@/lib/api'
import { IngestResults } from './Statements'

type Candidate = { message_id: string; sender: string; date: string; files: { name: string; size: number }[] }

/** Local only: dry run lists statement emails from the allowlisted senders; the user confirms before import. */
export function GmailConnect({ onDone }: { onDone: () => void }) {
  const [cands, setCands] = useState<Candidate[] | null>(null)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [results, setResults] = useState<IngestResult[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [days, setDays] = useState(90) // older statements: pick 1 or 2 years
  const [account, setAccount] = useState('')

  const find = async (switchAccount = false) => {
    setBusy(true); setError('')
    try {
      const r = await api.gmailSync({ dry_run: true, since_days: days, switch_account: switchAccount })
      setAccount(r.account || '')
      setCands(r.candidates)
      setPicked(new Set(r.candidates.map((c: Candidate) => c.message_id)))
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  const importNow = async () => {
    setBusy(true); setError('')
    try {
      const r = await api.gmailSync({ dry_run: false, since_days: days, confirm_ids: [...picked] })
      setResults(r.results)
      if (r.results.some((x: IngestResult) => x.status === 'added')) onDone()
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Import statements from Gmail</CardTitle>
        <CardDescription>Read-only access. Only statement emails from the supported banks (or the senders in your local profile) are searched; PDFs are decrypted with your local password patterns and deleted after parsing.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {(!cands || cands.length === 0) && !results && (
          <div className="flex flex-wrap items-center gap-2">
            <label className="text-sm text-muted-foreground" htmlFor="gmail-days">Look back</label>
            <select id="gmail-days" className="h-9 rounded-md border bg-background px-2 text-sm" value={days}
                    onChange={(e) => { setDays(Number(e.target.value)); setCands(null) }} disabled={busy}>
              <option value={90}>3 months</option>
              <option value={180}>6 months</option>
              <option value={365}>1 year</option>
              <option value={730}>2 years</option>
            </select>
            <Button onClick={() => find()} disabled={busy}>{busy ? 'Searching…' : 'Find statement emails'}</Button>
            <Button variant="ghost" onClick={() => find(true)} disabled={busy}
                    title="Opens Google's sign-in in your browser so you can pick the account">
              Use a different Google account
            </Button>
          </div>
        )}
        {account && <p className="text-xs text-muted-foreground">Reading the mailbox of {account}.</p>}
        {cands && cands.length === 0 && <p className="text-sm text-muted-foreground">No new statement emails in this period. Try a longer look-back.</p>}
        {cands && cands.length > 0 && !results && (
          <>
            <ul className="space-y-1 text-sm">
              {cands.map((c) => (
                <li key={c.message_id} className="flex items-center gap-2">
                  <input type="checkbox" checked={picked.has(c.message_id)} onChange={(e) => {
                    const n = new Set(picked); if (e.target.checked) n.add(c.message_id); else n.delete(c.message_id); setPicked(n)
                  }} />
                  <span>{c.sender}</span><span className="text-muted-foreground">{c.date}</span>
                  <span className="text-muted-foreground">({c.files.length} PDF)</span>
                </li>
              ))}
            </ul>
            <Button onClick={importNow} disabled={busy || picked.size === 0}>Import {picked.size} email(s)</Button>
          </>
        )}
        {error && <p className="text-sm text-destructive">{error}</p>}
        {results && <IngestResults results={results} />}
      </CardContent>
    </Card>
  )
}
