import { ArrowRight, Box, EyeOff, FileLock2, ShieldCheck, Sparkles } from 'lucide-react'
import type { Meta } from '@/lib/api'

/** Landing-page explainer, written for the hosted app: what happens to a statement before any AI sees it.
 *  Step 2 names where parsing really runs (features.sandbox), so the copy stays true when the mode changes. */
export function PrivacySteps({ meta }: { meta: Meta }) {
  const sandbox = meta.features.sandbox
  const parse = sandbox === 'remote'
    ? { t: 'Parsed in a Sandcovery sandbox', d: 'A fresh, isolated sandbox reads the PDF and returns only the transaction rows, then it is destroyed.' + (meta.features.sandbox_fallback === 'local-subprocess' ? ' If it is unavailable, a locked-down process on our server with no network is used instead.' : '') + ' No AI or vision model ever sees your PDF.' }
    : sandbox === 'local-subprocess'
      ? { t: 'Parsed in an isolated process', d: 'A locked-down parser process on our server, with no network access and no keys, reads the PDF and returns only the transaction rows. No AI or vision model ever sees your PDF.' }
      : { t: 'Parsed by plain code', d: 'Our own parser code reads the transaction table. No AI or vision model ever sees your PDF.' }
  const steps = [
    { icon: FileLock2, t: 'Uploaded to our server', d: 'Your PDF is only used for reading. The file itself is deleted right after parsing and never stored.' },
    { icon: Box, ...parse },
    { icon: EyeOff, t: 'Personal details removed', d: 'Names, account and card numbers, UPI IDs, PAN, phone and email become tokens before anything is saved.' },
    { icon: Sparkles, t: 'AI sees only safe text', d: 'Every message to the AI is checked for leftover personal data and blocked if any is found. Code does the math.' },
  ]

  return (
    <section className="mt-12 rounded-xl border border-primary/30 bg-primary/5 p-5" aria-labelledby="privacy-title">
      <div className="flex items-center gap-2">
        <ShieldCheck className="size-5 text-primary" />
        <h2 id="privacy-title" className="text-lg font-semibold">Your statements never reach the AI</h2>
      </div>
      <p className="mt-1 text-sm text-muted-foreground">Here is everything that happens before a single word goes to a language model.</p>

      <ol className="mt-4 grid gap-3 md:grid-cols-4">
        {steps.map(({ icon: Icon, t, d }, i) => (
          <li key={t} className="relative rounded-lg border bg-card p-3">
            <div className="flex items-center gap-2">
              <span className="flex size-6 items-center justify-center rounded-full bg-primary/15 text-xs font-bold text-primary">{i + 1}</span>
              <Icon className="size-4 text-primary" />
            </div>
            <div className="mt-2 text-sm font-semibold">{t}</div>
            <p className="mt-1 text-xs text-muted-foreground">{d}</p>
            {i < steps.length - 1 && <ArrowRight className="absolute top-1/2 -right-3 hidden size-4 -translate-y-1/2 text-primary/60 md:block" aria-hidden="true" />}
          </li>
        ))}
      </ol>

      <div className="mt-4 grid gap-2 text-xs sm:grid-cols-2">
        <div className="rounded-md border bg-card p-3">
          <div className="mb-1 font-semibold text-muted-foreground">On your statement</div>
          <code className="break-all text-foreground">UPI/615234567890/RAHUL SHARMA/rahul.s@okaxis/Dinner</code>
        </div>
        <div className="rounded-md border border-primary/40 bg-card p-3">
          <div className="mb-1 font-semibold text-primary">What the AI can see</div>
          <code className="break-all text-foreground">UPI/[REF]/[PERSON_1]/[UPI_1]/Dinner</code>
        </div>
      </div>
      <p className="mt-3 text-xs text-muted-foreground">After each answer, open "What the LLM saw" to check the exact text that was sent.</p>
    </section>
  )
}
