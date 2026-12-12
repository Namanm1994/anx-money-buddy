import React from 'react'

/** Tiny renderer for the report/chat subset: ##, numbered and bullet lists, **bold**. No HTML injection. */
function inline(text: string, key: string) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g)
  return parts.map((p, i) =>
    p.startsWith('**') && p.endsWith('**') ? <strong key={`${key}-${i}`}>{p.slice(2, -2)}</strong> : <React.Fragment key={`${key}-${i}`}>{p}</React.Fragment>,
  )
}

export function Markdown({ text }: { text: string }) {
  const lines = text.split('\n')
  const out: React.ReactNode[] = []
  let list: { ordered: boolean; items: string[] } | null = null
  const flush = () => {
    if (!list) return
    const items = list.items.map((it, i) => <li key={i}>{inline(it, `li${out.length}-${i}`)}</li>)
    out.push(list.ordered ? <ol key={out.length} className="ml-5 list-decimal space-y-1">{items}</ol> : <ul key={out.length} className="ml-5 list-disc space-y-1">{items}</ul>)
    list = null
  }
  lines.forEach((raw) => {
    const line = raw.trimEnd()
    const ol = line.match(/^\s*\d+[.)]\s+(.*)$/)
    const ul = line.match(/^\s*[-*]\s+(.*)$/)
    if (ol || ul) {
      const ordered = !!ol
      if (!list || list.ordered !== ordered) { flush(); list = { ordered, items: [] } }
      list.items.push((ol ?? ul)![1])
      return
    }
    flush()
    if (line.startsWith('## ')) out.push(<h4 key={out.length} className="mt-3 text-sm font-semibold">{line.slice(3)}</h4>)
    else if (line.trim()) out.push(<p key={out.length}>{inline(line, `p${out.length}`)}</p>)
  })
  flush()
  return <div className="space-y-2 text-sm leading-relaxed">{out}</div>
}
