import { useRef, useState } from 'react'
import { FileUp, Mail, Sparkles, Calculator, Bot, TimerReset, TriangleAlert, MessageCircleQuestion, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { api, type IngestResult, type Meta } from '@/lib/api'
import { IngestResults } from './Statements'
import { GmailConnect } from './GmailConnect'
import { AskBox } from './Chat'
import { PrivacySteps } from '@/components/PrivacySteps'
import { BrandMark } from '@/components/BrandMark'
import { UploadProgress, type UploadProgressState } from '@/components/UploadProgress'

const GMAIL_HOSTED_NOTE = 'Gmail Connect is available only when you run the app locally, not in the hosted version.'

export function Landing({ meta, onLoaded, queued, onQueue }: {
  meta: Meta; onLoaded: () => void; queued: string | null; onQueue: (q: string | null) => void
}) {
  const fileRef = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [results, setResults] = useState<IngestResult[] | null>(null)
  const [error, setError] = useState('')
  const [gmail, setGmail] = useState(false)
  const [progress, setProgress] = useState<UploadProgressState | null>(null)
  const hosted = meta.mode === 'hosted'

  const run = async (label: string, fn: () => Promise<{ results: IngestResult[] }>) => {
    setBusy(label); setError(''); setResults(null)
    if (label === 'sample') setProgress({ phase: 'sample', index: 0, names: [], sentPct: 0, done: [], startedAt: Date.now() })
    try {
      const r = await fn()
      setResults(r.results)
      if (r.results.some((x) => x.status === 'added')) onLoaded()
    } catch (e) { setError((e as Error).message) } finally { setBusy(null); setProgress(null) }
  }

  /** Files one at a time, so the progress shown is real; categorisation once at the end. */
  const uploadFiles = async (list: FileList) => {
    const files = Array.from(list)
    const names = files.map((f) => f.name)
    const done: IngestResult[] = []
    setBusy('upload'); setError(''); setResults(null)
    try {
      for (let i = 0; i < files.length; i++) {
        setProgress({ phase: 'sending', index: i, names, sentPct: 0, done: [...done], startedAt: Date.now() })
        try {
          const r = await api.uploadOne(
            files[i],
            (pct) => setProgress((p) => (p && p.index === i && p.phase === 'sending' ? { ...p, sentPct: pct } : p)),
            () => setProgress((p) => (p && p.index === i ? { ...p, phase: 'reading', startedAt: Date.now() } : p)),
          )
          done.push(...r.results.map((x) => ({ ...x, name: x.name ?? files[i].name })))
        } catch (e) {
          done.push({ name: files[i].name, file_id: '', status: 'error', account_id: '', period: '', transactions: 0,
                      reconciled: null, gap: null, warnings: [], error: (e as Error).message })
        }
        setResults([...done])
      }
      if (done.some((x) => x.status === 'added')) {
        setProgress({ phase: 'sorting', index: files.length, names, sentPct: 100, done: [...done], startedAt: Date.now() })
        try { await api.categorize() } catch { /* best effort: rows stay Uncategorised, as before */ }
        onLoaded()
      }
    } finally { setBusy(null); setProgress(null) }
  }

  const sample = <Button size="lg" variant={hosted ? 'default' : 'outline'} disabled={!!busy} onClick={() => run('sample', api.sample)}><Sparkles className="size-4" /> Try with sample data</Button>
  const upload = <Button size="lg" variant={hosted ? 'outline' : 'default'} disabled={!!busy} onClick={() => fileRef.current?.click()}><FileUp className="size-4" /> Upload statements</Button>
  const mail = meta.features.gmail
    ? <Button size="lg" variant="outline" disabled={!!busy} onClick={() => setGmail(true)}><Mail className="size-4" /> Connect Gmail</Button>
    : <Button size="lg" variant="outline" disabled title={GMAIL_HOSTED_NOTE} className="h-auto py-1.5">
        <Mail className="size-4" />
        <span className="flex flex-col items-start leading-tight">
          <span>Connect Gmail</span>
          <span className="text-[11px] font-normal text-muted-foreground">Local version only</span>
        </span>
      </Button>

  return (
    <div className="mx-auto max-w-3xl px-4 py-16">
      <h1 className="flex items-center gap-3 text-4xl font-bold tracking-tight"><BrandMark className="size-11" />{meta.app_name}</h1>
      <p className="mt-4 text-lg text-muted-foreground">
        Drop in your bank and card statements. Get exact numbers on where your money goes, which subscriptions overlap,
        and how much more you could save and invest, with the AI never seeing your personal details or doing the math.
      </p>
      <div className="mt-8 flex flex-wrap gap-3">
        {hosted ? <>{sample}{upload}{mail}</> : <>{upload}{mail}{sample}</>}
        <input ref={fileRef} type="file" multiple accept=".pdf,.csv,.txt" className="hidden"
          onChange={(e) => { if (e.target.files?.length) { void uploadFiles(e.target.files); e.target.value = '' } }} />
      </div>
      {hosted && (
        <p role="note" className="mt-3 flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-300">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" />
          <span>Password-protected PDFs don't work here. Upload an unlocked copy: download the statement again without a password, or print it to PDF.</span>
        </p>
      )}
      <div className="mt-6">
        <label className="mb-1.5 block text-sm text-muted-foreground">Optional: ask a question now. We'll answer it as soon as your statements are loaded.</label>
        {queued
          ? <div className="flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-sm">
              <MessageCircleQuestion className="size-4 shrink-0 text-primary" />
              <span className="flex-1">{queued}</span>
              <span className="text-xs text-muted-foreground">answered after loading</span>
              <Button variant="ghost" size="sm" onClick={() => onQueue(null)} aria-label="Remove question"><X className="size-4" /></Button>
            </div>
          : <AskBox onAsk={onQueue} placeholder="e.g. Where am I leaking money?" />}
      </div>
      <p className="mt-3 text-xs text-muted-foreground">{meta.upload_notice}</p>
      {progress && <UploadProgress p={progress} />}
      {busy && !progress && <p className="mt-4 text-sm text-muted-foreground">Working…</p>}
      {error && <p className="mt-4 text-sm text-destructive">{error}</p>}
      {gmail && <div className="mt-6"><GmailConnect onDone={onLoaded} /></div>}
      {results && <div className="mt-6"><IngestResults results={results} /></div>}

      <PrivacySteps meta={meta} />

      <div className="mt-6 grid gap-3 sm:grid-cols-2">
        {[
          { icon: Calculator, t: 'Exact numbers', d: 'Code does every calculation. The AI can only point at figures, so it cannot misquote them.' },
          hosted
            ? { icon: TimerReset, t: 'Nothing kept', d: 'Your data lives in memory for this browser session only. Press Delete data at any time, and it is wiped automatically after 2 hours idle.' }
            : { icon: Bot, t: 'Works with your AI', d: 'The same read-only tools are available over MCP for Claude Desktop and other clients.' },
        ].map(({ icon: Icon, t, d }) => (
          <Card key={t}><CardContent className="pt-4"><Icon className="size-5 text-primary" /><div className="mt-2 text-sm font-semibold">{t}</div><p className="mt-1 text-xs text-muted-foreground">{d}</p></CardContent></Card>
        ))}
      </div>
      <p className="mt-10 text-xs text-muted-foreground">{meta.disclaimer}</p>
    </div>
  )
}
