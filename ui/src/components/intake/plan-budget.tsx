import { AlertTriangle, Check } from 'lucide-react'
import type { BudgetBundle, DesignPlan, ResourceEstimate } from '@/contracts/types'
import type { SutraState } from '@/model/state'
import { money, plural } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Amount, EstimateWhy } from '@/components/common/estimate'
import type { DesignFix } from './shapes'

const COLUMNS = ['At least', 'Expected', 'Gets']
const GRID = 'grid grid-cols-3 gap-x-3 sm:grid-cols-[minmax(0,1fr)_repeat(3,92px)]'
const amount = (dim: 'cost_usd' | 'turns', n: number) => (dim === 'cost_usd' ? money(n) : plural(n, 'turn'))

/** What each unit needs and gets, and whether the plan has enough. */
export function PlanBudget({ state, fixes, changed, disabled, onFix }: {
  state: SutraState
  fixes: DesignFix[]
  /** The user edited the structure or the budget: these amounts are for the plan as proposed. */
  changed: boolean
  disabled?: boolean
  onFix: (f: DesignFix) => void
}) {
  const { structure, contract, plan } = state.intake
  const rows: { title: string; estimate?: ResourceEstimate | null; gets: BudgetBundle; reason?: string }[] = structure
    ? structure.children.map((c) => {
        const unit = plan?.units?.find((u) => u.key === c.key)
        return { title: c.title, estimate: c.estimate, gets: unit?.grant ?? c.budget, reason: unit?.reason }
      })
    : contract?.budget
      ? [{ title: 'The whole job', estimate: state.units[state.project.rootUnitId ?? '']?.estimates.at(-1)?.estimate, gets: contract.budget }]
      : []
  if (!rows.length) return null
  return (
    <div className="space-y-3 border-t p-5" data-testid="plan-budget">
      <div className="text-[11px] font-medium text-muted-foreground">What it needs and gets</div>
      {plan && <Enough plan={plan} estimated={rows.every((r) => r.estimate)} fixes={fixes} disabled={disabled} onFix={onFix} />}
      {changed && <p className="text-[12px] text-muted-foreground">These amounts are for the plan as proposed, before your changes.</p>}
      <div>
        <div className={cn(GRID, 'pb-1.5 text-right text-[11px] text-faint')}>
          <span className="hidden sm:block" />
          {COLUMNS.map((c) => <span key={c}>{c}</span>)}
        </div>
        <ul className="divide-y border-y">
          {rows.map((r, i) => (
            <li key={i} className={cn(GRID, 'gap-y-1 py-2.5 text-right text-[13px]')} data-testid="plan-unit">
              <span className="col-span-3 min-w-0 truncate text-left font-semibold sm:col-span-1">{r.title}</span>
              {r.estimate ? <Amount value={r.estimate.minimum} /> : <span className="text-faint">–</span>}
              {r.estimate ? <Amount value={r.estimate.expected} /> : <span className="text-faint">–</span>}
              <Amount value={r.gets} className={cn('font-semibold', tone(r.gets, r.estimate))} />
              <div className="col-span-full text-left">
                {r.reason && <p className="text-[12px] text-muted-foreground first-letter:uppercase">{r.reason}</p>}
                <EstimateWhy estimate={r.estimate} />
              </div>
            </li>
          ))}
        </ul>
      </div>
      {plan && structure && (
        <dl className="space-y-1.5 text-[12.5px]">
          <Kept label="Kept for the parent's own work" hint="planning, checking and joining" value={plan.own} />
          <Kept label="Shared safety margin" hint="for whichever unit runs over" value={plan.pot} />
          <Kept label="Not given out" hint="stays available" value={plan.unallocated} />
        </dl>
      )}
    </div>
  )
}

/** Red below what the work takes at the least, amber below what is expected. */
function tone(gets: BudgetBundle, e: ResourceEstimate | null | undefined): string {
  const under = (b: BudgetBundle) => gets.cost_usd < b.cost_usd - 0.0005 || gets.turns < b.turns
  return !e ? '' : under(e.minimum) ? 'text-failed' : under(e.expected) ? 'text-blocked' : ''
}

function Kept({ label, hint, value }: { label: string; hint: string; value: BudgetBundle }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="min-w-0">{label} <span className="text-faint">· {hint}</span></dt>
      <dd className="tabular shrink-0">{money(value.cost_usd)} <span className="text-faint">· {value.turns} turns</span></dd>
    </div>
  )
}

function Enough({ plan, estimated, fixes, disabled, onFix }: {
  plan: DesignPlan
  /** Every unit has an estimate; without one, nobody knows whether it is enough. */
  estimated: boolean
  fixes: DesignFix[]
  disabled?: boolean
  onFix: (f: DesignFix) => void
}) {
  const short = (c: 'minimum' | 'not_feasible', by: BudgetBundle) =>
    (['cost_usd', 'turns'] as const).filter((d) => plan.cases[d] === c).map((d) => amount(d, by[d])).join(' and ')
  const missing = short('not_feasible', plan.short_minimum)
  const tight = short('minimum', plan.short)
  if (!missing && !tight)
    return estimated && (
      <p className="flex gap-2 text-[13px]">
        <Check className="mt-0.5 size-3.5 shrink-0 text-final" aria-hidden /> There is enough: every unit gets what its work is expected to need.
      </p>
    )
  return (
    <div role="alert" className={cn('rounded-xl border px-3 py-2.5 text-[13px]', missing ? 'border-failed/40 bg-failed/8' : 'border-blocked/40 bg-blocked/8')}>
      <div className="flex gap-2">
        <AlertTriangle className={cn('mt-0.5 size-3.5 shrink-0', missing ? 'text-failed' : 'text-blocked')} aria-hidden />
        <div className="space-y-0.5">
          {missing && <p><span className="font-medium">Not enough: {missing} short</span> of the least this plan needs.</p>}
          {tight && <p>{missing ? 'Also tight' : <span className="font-medium">Tight</span>}: {tight} short of what is expected. The least is covered.</p>}
        </div>
      </div>
      {fixes.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-1.5 pl-5.5">
          {fixes.map((f) => (
            <Button key={f.label} variant="outline" size="xs" disabled={disabled} onClick={() => onFix(f)}>{f.label}</Button>
          ))}
        </div>
      )}
    </div>
  )
}
