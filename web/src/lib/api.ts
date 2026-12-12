export type Fact = { id: string; value: string; display: string }

export type Meta = {
  app_name: string
  mode: 'local' | 'hosted'
  llm: { provider: string; model: string }
  features: { gmail: boolean; uploads: boolean; sandbox: string }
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

export const api = {
  meta: () => req<Meta>('GET', '/api/meta'),
  sample: () => req<{ results: IngestResult[] }>('POST', '/api/sample'),
  upload: (files: FileList | File[]) => {
    const fd = new FormData()
    Array.from(files).forEach((f) => fd.append('files', f))
    return req<{ results: IngestResult[] }>('POST', '/api/upload', undefined, fd)
  },
  deleteData: () => req<{ deleted: boolean }>('DELETE', '/api/data'),
  statements: () => req<{ statements: Record<string, string | number | boolean | null>[] }>('GET', '/api/statements'),
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  tool: <T = any>(name: string, args: Record<string, unknown> = {}) => req<T>('POST', `/api/tools/${name}`, args),
  home: <T = any>() => req<T>('GET', '/api/dashboard/home'),
  categoryPie: <T = any>(period: string) => req<T>('GET', `/api/dashboard/category_pie?period=${encodeURIComponent(period)}&top=6`),
  report: () => req<ReportResult>('POST', '/api/report'),
  chat: (message: string) => req<ChatResult>('POST', '/api/chat', { message }),
  overview: () => req<ChatResult>('POST', '/api/overview'),
  gmailSync: (body: { since_days?: number; dry_run: boolean; confirm_ids?: string[] }) =>
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    req<any>('POST', '/api/gmail/sync', body),
}

export const num = (f: Fact | undefined | null) => (f ? Number(f.value) : 0)
