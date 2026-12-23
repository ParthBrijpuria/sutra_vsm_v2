import type { BudgetBundle, ResourceEstimate } from '@/contracts/types'
import { bundle, duration, money } from '@/lib/format'
import { Disclosure } from '@/components/ui/disclosure'

const BASIS: Record<ResourceEstimate['basis'], string> = {
  past_outcomes: 'Based on similar finished work.',
  observed_rates: 'Based on what this run has cost so far.',
  breakdown: 'Based on a breakdown of the work.',
  fallback: 'Only a rough guess.',
}

/** "$1.20" with turns, and time when there is any, small beneath it. */
export function Amount({ value, className }: { value: BudgetBundle; className?: string }) {
  return (
    <div className="tabular">
      <div className={className}>{money(value.cost_usd)}</div>
      <div className="text-[10.5px] text-faint">{[`${value.turns} turns`, value.seconds > 0 && duration(value.seconds)].filter(Boolean).join(' · ')}</div>
    </div>
  )
}

/** Why a unit's work costs what it does: one line, with the rest of the estimate on demand. */
export function EstimateWhy({ estimate: e }: { estimate: ResourceEstimate | null | undefined }) {
  if (!e) return <p className="text-[12px] text-faint">No estimate</p>
  const rows = [
    ['Could reach', `${bundle(e.high)}${e.uncertainty ? `: ${e.uncertainty}` : ''}`],
    ['Assumes', e.assumptions],
    ['Evidence', e.evidence],
    ['Risks shared with other units', e.shared_risks?.join(', ')],
  ].filter(([, v]) => v)
  return (
    <Disclosure summaryClassName="text-[12px] text-muted-foreground" summary={`${e.activities.map((a) => a.work).join('; ')}. ${BASIS[e.basis]}`} testId="estimate-why">
      {rows.map(([k, v]) => (
        <p key={k}>
          <span className="text-muted-foreground">{k}:</span> {v}
        </p>
      ))}
    </Disclosure>
  )
}
