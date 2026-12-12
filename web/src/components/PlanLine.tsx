import { ListChecks } from 'lucide-react'

/** D24: the agent's 1-3 step plan from its first LLM call, shown above the answer. */
export function PlanLine({ plan }: { plan?: string }) {
  if (!plan) return null
  return (
    <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
      <ListChecks className="mt-0.5 size-3.5 shrink-0" />
      <span><span className="font-semibold">Plan:</span> {plan}</span>
    </p>
  )
}
