export type Fact = { id: string; value: string; display: string }

export type Meta = {
  app_name: string
  mode: 'local' | 'hosted'
  llm: { provider: string; model: string }
  features: { gmail: boolean; uploads: boolean; sandbox: string; sandbox_fallback?: string }
  limits: Record<string, number>
  session: { data: string; statements: number }
  disclaimer: string
  upload_notice: string
}

export type IngestResult = {
  name?: string; file_id: string; status: 'added' | 'duplicate' | 'error'; account_id: string; period: string
  transactions: number; reconciled: boolean | null; gap: string | null; warnings: string[]; error: string
}

export type TraceEntry = {
  status: 'sent' | 'blocked' | 'error'; summary: string; request: unknown; response: unknown
  blocked_type: string | null; blocked_source: string | null; ms: number; model?: string
}

export type Blocked = { type: string; label: string; source: 'user' | 'pipeline' } | null

export type ChatResult = {
  answer: string; status: string; notice: string; steps: { round: number; tool: string; args: object; ok: boolean; error?: string }[]
  trace: TraceEntry[]; facts_used: { id: string; label: string; display: string }[]; blocked: Blocked
  counts: { rounds?: number; tool_calls?: number; llm_calls?: number; seconds?: number }
  charts: unknown[]; suggestions: string[]; model?: string; plan?: string
}

export type Opportunity = { title: string; kind: string; detail: string; yearly_saving: Fact | null }

export type ReportResult = {
  report: string; status: string; notice: string; opportunities: Opportunity[]
  facts: { id: string; label: string; display: string }[]; trace: TraceEntry[]; cached: boolean; blocked: Blocked
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

async function req<T>(method: string, url: string, body?: unknown, form?: FormData): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: form ?? (body !== undefined ? JSON.stringify(body) : undefined),
    credentials: 'same-origin',
  })
  if (!res.ok) {
    let msg = res.statusText
    try { msg = (await res.json()).detail ?? msg } catch { /* not json */ }
    throw new ApiError(res.status, typeof msg === 'string' ? msg : JSON.stringify(msg))
  }
  return res.json() as Promise<T>
}

/* Currency: every account keeps its own currency. The dashboard shows one currency at a time
   (the server picks the one with most transactions unless asked) and never adds currencies together. */
let activeCurrency: string | null = null
let currencySymbol = '₹'
export const setActiveCurrency = (code: string | null) => { activeCurrency = code }
export const getActiveCurrency = () => activeCurrency
export const setCurrencySymbol = (symbol: string | undefined) => { if (symbol) currencySymbol = symbol }
const curQ = () => (activeCurrency ? `&currency=${encodeURIComponent(activeCurrency)}` : '')

/** Axis labels: lakh for rupees, k/M elsewhere. Exact amounts always come from fact.display. */
export const compactMoney = (v: number) => {
  const s = currencySymbol, a = Math.abs(v)
  if (s === '₹') return a >= 100000 ? `₹${(v / 100000).toFixed(1)}L` : a >= 1000 ? `₹${(v / 1000).toFixed(0)}k` : `₹${v}`
  return a >= 1000000 ? `${s}${(v / 1000000).toFixed(1)}M` : a >= 1000 ? `${s}${(v / 1000).toFixed(0)}k` : `${s}${v}`
}

export const api = {
  meta: () => req<Meta>('GET', '/api/meta'),
  sample: () => req<{ results: IngestResult[] }>('POST', '/api/sample'),
  upload: (files: FileList | File[]) => {
    const fd = new FormData()
    Array.from(files).forEach((f) => fd.append('files', f))
    return req<{ results: IngestResult[] }>('POST', '/api/upload', undefined, fd)
  },
  /** One file, with upload progress (0-100) while it is being sent. The server then parses it; that part
   *  has no percentage, so the caller shows it as "reading". Categorisation is left to categorize(). */
  uploadOne: (file: File, onSent: (pct: number) => void, onReading: () => void) =>
    new Promise<{ results: IngestResult[] }>((resolve, reject) => {
      const fd = new FormData()
      fd.append('files', file)
      const xhr = new XMLHttpRequest()
      xhr.open('POST', '/api/upload?categorize=false')
      xhr.withCredentials = true
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) onSent(Math.round((e.loaded / e.total) * 100)) }
      xhr.upload.onload = () => { onSent(100); onReading() }
      xhr.onload = () => {
        let body: any = null
        try { body = JSON.parse(xhr.responseText) } catch { /* not json */ }
        if (xhr.status >= 200 && xhr.status < 300 && body) resolve(body)
        else {
          const d = body?.detail
          reject(new ApiError(xhr.status, typeof d === 'string' ? d : d ? JSON.stringify(d) : (xhr.statusText || 'Upload failed')))
        }
      }
      xhr.onerror = () => reject(new ApiError(0, 'Could not reach the app. Is it still running?'))
      xhr.send(fd)
    }),
  categorize: () => req<{ categorize: unknown }>('POST', '/api/categorize'),
  deleteData: () => req<{ deleted: boolean }>('DELETE', '/api/data'),
  statements: () => req<{ statements: Record<string, string | number | boolean | null>[] }>('GET', '/api/statements'),
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  tool: <T = any>(name: string, args: Record<string, unknown> = {}) =>
    req<T>('POST', `/api/tools/${name}`, activeCurrency ? { ...args, currency: activeCurrency } : args),
  home: <T = any>() => req<T>('GET', `/api/dashboard/home?${curQ().slice(1)}`),
  categoryPie: <T = any>(period: string) => req<T>('GET', `/api/dashboard/category_pie?period=${encodeURIComponent(period)}&top=6${curQ()}`),
  report: () => req<ReportResult>('POST', '/api/report'),
  chat: (message: string) => req<ChatResult>('POST', '/api/chat', { message }),
  overview: () => req<ChatResult>('POST', '/api/overview'),
  gmailSync: (body: { since_days?: number; dry_run: boolean; confirm_ids?: string[]; switch_account?: boolean }) =>
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    req<any>('POST', '/api/gmail/sync', body),
}

export const num = (f: Fact | undefined | null) => (f ? Number(f.value) : 0)
