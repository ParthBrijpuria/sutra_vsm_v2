import type { ApprovalModel, BudgetRequestModel, SutraState } from '@/model/state'
import type { BudgetBundle } from '@/contracts/types'
import { bundle } from '@/lib/format'

/** The request that nobody above could pay, when that is what this alarm is about. */
export function requestBehind(a: ApprovalModel, state: SutraState): BudgetRequestModel | null {
  const r = a.unitId ? state.units[a.unitId]?.request : null
  return r && r.event.request_id === a.toolInput?.request_id ? r : null
}

/** A unit's request for more budget, in its own words. Old requests, and those Sutra makes for a unit, only have a reason. */
export function BudgetRequest({ request: r, status }: { request: BudgetRequestModel; status?: string }) {
  const { amount, least, estimate, done, left, reason, if_refused } = r.event
  const text = (b: BudgetBundle) => bundle({ ...b, seconds: 0 })
  const finish = estimate && text({ ...estimate.expected, cost_usd: Math.max(0, estimate.expected.cost_usd - r.spent.cost_usd), turns: Math.max(0, estimate.expected.turns - r.spent.turns) })
  const rows = [['Done', done], ['Left to do', left], ["Why it's short", reason], ['Without it', if_refused]].filter(([, v]) => v)
  return (
    <div className="space-y-2 rounded-lg border px-3 py-2.5 text-[12.5px]" data-testid="budget-request">
      <div>
        <p className="font-medium">Asks for {text(amount)} more</p>
        {finish && (
          <p className="text-muted-foreground">
            It needs {finish} to finish.{least && (least.cost_usd > 0 || least.turns > 0) && ` Less than ${text(least)} more doesn't help.`}
          </p>
        )}
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-muted-foreground">{k}</dt>
            <dd className="min-w-0 break-words">{v}</dd>
          </div>
        ))}
      </dl>
      {status && <p className="text-muted-foreground">{status}</p>}
    </div>
  )
}
