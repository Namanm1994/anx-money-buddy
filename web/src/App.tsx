import { useCallback, useEffect, useState } from 'react'
import { Trash2, Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api, type ChatResult, type Meta } from '@/lib/api'
import { AgentOverview } from '@/views/AgentOverview'
import { Landing } from '@/views/Landing'
import { Home } from '@/views/Home'
import { Details } from '@/views/Details'
import { Report } from '@/views/Report'
import { BrandMark } from '@/components/BrandMark'
import { AskBox, ChatTurns, useChat } from '@/views/Chat'

export default function App() {
  const [meta, setMeta] = useState<Meta | null>(null)
  const [version, setVersion] = useState(0)
  const [showLanding, setShowLanding] = useState(false)
  const [error, setError] = useState('')
  const [tab, setTab] = useState('overview')
  const chat = useChat()
  // A question typed on the landing page is held until the statements finish loading
  const [queued, setQueued] = useState<string | null>(null)
  const [ov, setOv] = useState<{ version: number; result: ChatResult | null; loading: boolean; error: string }>({ version: -1, result: null, loading: false, error: '' })

  const refresh = useCallback(() => {
    api.meta().then((m) => { setMeta(m); document.title = m.app_name }).catch((e) => setError(e.message))
  }, [])
  useEffect(refresh, [refresh])

  // D19: run one agent overview turn per data version (static dashboard renders immediately regardless)
  const hasData = (meta?.session.statements ?? 0) > 0
  useEffect(() => {
    if (!hasData || ov.version === version) return
    setOv({ version, result: null, loading: true, error: '' })
    api.overview().then((r) => setOv({ version, result: r, loading: false, error: '' }))
      .catch((e) => setOv({ version, result: null, loading: false, error: e.message }))
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasData, version])

  if (error) return <div className="p-8 text-destructive">Could not reach the API: {error}</div>
  if (!meta) return <div className="p-8 text-muted-foreground">Loading…</div>

  const loaded = () => {
    setShowLanding(false); setVersion((v) => v + 1); refresh()
    if (queued) { chat.ask(queued); setQueued(null) }
  }
  if (meta.session.statements === 0 || showLanding) return <Landing meta={meta} onLoaded={loaded} queued={queued} onQueue={setQueued} />

  const wipe = async () => {
    if (!confirm('Delete all loaded statements and analysis from this session?')) return
    await api.deleteData(); refresh()
  }

  return (
    <div className="mx-auto max-w-7xl px-4 py-6">
      <header className="mb-4 flex flex-wrap items-center gap-3">
        <h1 className="flex items-center gap-2 text-xl font-bold"><BrandMark />{meta.app_name}</h1>
        {meta.session.data === 'sample' && <Badge variant="warning">sample data</Badge>}
        <Badge variant="muted">model: {meta.llm.model}</Badge>
        <div className="ml-auto flex gap-2">
          <Button variant="outline" size="sm" onClick={() => setShowLanding(true)}><Upload className="size-4" />Add data</Button>
          <Button variant="ghost" size="sm" onClick={wipe}><Trash2 className="size-4" />Delete data</Button>
        </div>
      </header>
      <Tabs value={tab} onValueChange={setTab}>
        <div className="flex flex-wrap items-center gap-3">
          <TabsList>
            <TabsTrigger value="overview">Home</TabsTrigger>
            <TabsTrigger value="details">Details</TabsTrigger>
            <TabsTrigger value="report">Savings report</TabsTrigger>
          </TabsList>
          <AskBox className="min-w-64 flex-1" onAsk={chat.ask} busy={chat.busy} />
        </div>
        <ChatTurns turns={chat.turns} onClose={chat.clear} />
        <TabsContent value="overview"><Home version={version} top={<AgentOverview result={ov.result} loading={ov.loading} error={ov.error} onAsk={chat.ask} />} /></TabsContent>
        <TabsContent value="details"><Details version={version} /></TabsContent>
        <TabsContent value="report"><Report /></TabsContent>
      </Tabs>
      <footer className="mt-10 text-xs text-muted-foreground">{meta.disclaimer}</footer>
    </div>
  )
}
