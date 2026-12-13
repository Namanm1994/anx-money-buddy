import { ArrowRight, Box, EyeOff, FileLock2, ShieldCheck, Sparkles } from 'lucide-react'
import type { Meta } from '@/lib/api'

/** Landing-page explainer: what happens to a statement before any AI sees it. */
export function PrivacySteps({ meta }: { meta: Meta }) {
  const hosted = meta.mode === 'hosted'
  const sandboxed = meta.features.sandbox !== 'off'
  const steps = [
    {
      icon: FileLock2, t: hosted ? 'Opened in memory' : 'Opened on your computer',
      d: 'PDF passwords are tried locally and never leave. Files are deleted right after reading.',
    },
    {
      icon: Box, t: sandboxed ? 'Read in a locked sandbox' : 'Read by our own code',
      d: sandboxed ? 'Parsing runs in an isolated box with no internet. No AI or vision model ever sees your PDF.'
        : 'Plain code reads the table. No AI or vision model ever sees your PDF.',
    },
    {
      icon: EyeOff, t: 'Personal details removed',
      d: 'Names, account and card numbers, UPI IDs, PAN, phone and email become tokens before anything is stored.',
    },
    {
      icon: Sparkles, t: 'AI sees only safe text',
      d: 'Every message to the AI is checked for leftover personal data and blocked if any is found. Code does the math.',
    },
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
