import { useCallback, useEffect, useState } from 'react'
import { Trash2, Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api, type Meta } from '@/lib/api'
import { Landing } from '@/views/Landing'
import { Overview } from '@/views/Overview'
import { Subscriptions } from '@/views/Subscriptions'
import { Compare } from '@/views/Compare'
import { Report } from '@/views/Report'
import { Chat } from '@/views/Chat'

export default function App() {
  const [meta, setMeta] = useState<Meta | null>(null)
  const [version, setVersion] = useState(0)
  const [showLanding, setShowLanding] = useState(false)
  const [error, setError] = useState('')

  const refresh = useCallback(() => {
    api.meta().then((m) => { setMeta(m); document.title = m.app_name }).catch((e) => setError(e.message))
  }, [])
  useEffect(refresh, [refresh])

  if (error) return <div className="p-8 text-destructive">Could not reach the API: {error}</div>
  if (!meta) return <div className="p-8 text-muted-foreground">Loading…</div>

  const loaded = () => { setShowLanding(false); setVersion((v) => v + 1); refresh() }
  if (meta.session.statements === 0 || showLanding) return <Landing meta={meta} onLoaded={loaded} />

  const wipe = async () => {
    if (!confirm('Delete all loaded statements and analysis from this session?')) return
    await api.deleteData(); refresh()
  }

  return (
    <div className="mx-auto max-w-7xl px-4 py-6">
      <header className="mb-4 flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-bold">{meta.app_name}</h1>
        {meta.session.data === 'sample' && <Badge variant="warning">sample data</Badge>}
        <Badge variant="muted">model: {meta.llm.model}</Badge>
        <div className="ml-auto flex gap-2">
          <Button variant="outline" size="sm" onClick={() => setShowLanding(true)}><Upload className="size-4" />Add data</Button>
          <Button variant="ghost" size="sm" onClick={wipe}><Trash2 className="size-4" />Delete data</Button>
        </div>
      </header>
      <Tabs defaultValue="overview">
        <TabsList>
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="subscriptions">Subscriptions</TabsTrigger>
          <TabsTrigger value="compare">Month vs month</TabsTrigger>
          <TabsTrigger value="report">Savings report</TabsTrigger>
          <TabsTrigger value="chat">Ask</TabsTrigger>
        </TabsList>
        <TabsContent value="overview"><Overview version={version} /></TabsContent>
        <TabsContent value="subscriptions"><Subscriptions version={version} /></TabsContent>
        <TabsContent value="compare"><Compare version={version} /></TabsContent>
        <TabsContent value="report"><Report /></TabsContent>
        <TabsContent value="chat"><Chat /></TabsContent>
      </Tabs>
      <footer className="mt-10 text-xs text-muted-foreground">{meta.disclaimer}</footer>
    </div>
  )
}
