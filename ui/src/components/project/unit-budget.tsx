import type { ReactNode } from 'react'
import { AlertTriangle, Check } from 'lucide-react'
import type { BudgetBundle } from '@/contracts/types'
import type { SutraState, UnitModel } from '@/model/state'
import { leftOf } from '@/model/fold'
import { useProjectEntry } from '@/store/store'
import { bundle, money, since } from '@/lib/format'
import { cn } from '@/lib/utils'
import { BudgetTable, Section } from '@/components/common/bits'
import { Amount, EstimateWhy } from '@/components/common/estimate'
import { BudgetRequest, requestBehind } from '@/components/common/budget-request'
import { Disclosure } from '@/components/ui/disclosure'

/** A unit's money: does it have enough, why this amount, and how it changed. */
export function UnitBudget({ state, unit, projectId }: { state: SutraState; unit: UnitModel; projectId: string }) {
  const b = unit.budget
  const settled = unit.state === 'accepted' || unit.state === 'final'
  const last = unit.estimates.at(-1)
  const e = last?.estimate
  const all = { cost_usd: leftOf(b, 'cost_usd'), turns: leftOf(b, 'turns'), seconds: 0 }
  // The planned margin is for its units, so its own work doesn't count on it.
  const margin = !settled && b.own && b.reserve
  const left = margin ? { cost_usd: all.cost_usd - margin.cost_usd, turns: all.turns - margin.turns, seconds: 0 } : all
  // An own-work estimate is what was still to do when it was made; one for the whole job includes what was already spent.
  const used = (d: 'cost_usd' | 'turns') => (last?.ownWork ? b.spent[d] - last.spentBefore[d] : b.treeSpent[d])
  const past = !!e && (used('cost_usd') > e.expected.cost_usd || used('turns') > e.expected.turns)
  // After a split, an estimate of the whole job says nothing about what the unit still does itself.
  const finish = e && !past && (unit.kind !== 'viable' || last.ownWork) ? { cost_usd: e.expected.cost_usd - used('cost_usd'), turns: e.expected.turns - used('turns'), seconds: 0 } : null
  const own = unit.kind === 'viable' ? ' for its own work' : ''
  const { request } = unit
  const above = unit.parentId && state.units[unit.parentId]?.title
  const asksYou = Object.values(state.approvals).some((a) => a.status === 'pending' && requestBehind(a, state) === request)
  return (
    <Section title="Budget" aside={<span className="text-[11px] text-faint">spent of granted</span>}>
      <Verdict all={all} left={left} finish={finish} past={past} settled={settled} own={own} />
      {request && (asksYou || !request.decision?.granted) && !settled && (
        <BudgetRequest request={request} status={asksYou ? 'No unit above can pay it: it waits for you.' : request.decision ? `Not granted: ${request.decision.reason}` : above ? `Waiting for the Manager of ${above}.` : undefined} />
      )}
      <BudgetTable allowed={b.allocated} spent={b.treeSpent} reserve={b.reserve} reserveLabel={b.own ? 'Shared safety margin for its units' : undefined} settled={settled} />
      {unit.kind === 'viable' && (
        <p className="text-[11.5px] text-muted-foreground">Includes what its units spent. Carved out to units: {money(b.delegated.cost_usd)} · {b.delegated.turns} turns.</p>
      )}
      {b.own && !settled && <p className="text-[11.5px] text-muted-foreground">Kept for its own work: {bundle({ ...b.own, seconds: 0 })}</p>}
      <dl className="grid grid-cols-3 gap-2 text-[13px]" data-testid="unit-funding">
        <Stat label={last?.ownWork ? 'Estimated, own work' : 'Estimated'}>{e ? <Amount value={e.expected} /> : <span className="text-faint">No estimate</span>}</Stat>
        <Stat label={`Left${own}`}><Amount value={{ ...left, cost_usd: Math.max(0, left.cost_usd), turns: Math.max(0, left.turns) }} /></Stat>
        <Stat label="To finish">{settled ? 'Done' : finish ? <Amount value={finish} /> : <span className="text-faint">{past ? 'Past its estimate' : 'Unknown'}</span>}</Stat>
      </dl>
      {e && <EstimateWhy estimate={e} />}
      <FundingChanges state={state} unit={unit} projectId={projectId} />
    </Section>
  )
}

function Stat({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-[11px] text-muted-foreground">{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function Verdict({ all, left, finish, past, settled, own }: { all: BudgetBundle; left: BudgetBundle; finish: BudgetBundle | null; past: boolean; settled: boolean; own: string }) {
  const over = [all.cost_usd < -0.0005 && money(-all.cost_usd), all.turns < 0 && `${-all.turns} turns`].filter(Boolean).join(' and ')
  const lacks = finish && [finish.cost_usd > left.cost_usd + 0.0005 && money(finish.cost_usd - left.cost_usd), finish.turns > left.turns && `${finish.turns - left.turns} turns`].filter(Boolean).join(' and ')
  const [color, text] = over
    ? ['text-failed', `Over its budget${own} by ${over}.`]
    : settled
      ? ['', '']
      : lacks
        ? ['text-blocked', `Short${own}: it needs about ${lacks} more to finish.`]
        : past
          ? ['text-blocked', 'It has used more than estimated and is still working.']
          : finish
            ? ['text-final', `It has enough to finish${own && ' its own work'}.`]
            : ['', '']
  if (!text) return null
  const Icon = color === 'text-final' ? Check : AlertTriangle
  return (
    <p className="flex gap-2 text-[13px]" data-testid="unit-enough">
      <Icon className={cn('mt-0.5 size-3.5 shrink-0', color)} aria-hidden /> {text}
    </p>
  )
}

/** Every change to what the unit has or is expected to need, newest first, with its reason. */
function FundingChanges({ state, unit, projectId }: { state: SutraState; unit: UnitModel; projectId: string }) {
  const events = useProjectEntry(projectId)?.replayer.all ?? []
  const name = (id: string | null | undefined) => (id && state.units[id]?.title) || 'you'
  const rows: { seq: number; ts: string; text: string; why?: string | null }[] = []
  let why = '' // the plan of the unit above says why the grant that follows isn't the expected amount
  for (const e of events.slice(0, state.count)) {
    if (e.type === 'budget_planned') why = e.units.find((x) => x.unit_id === unit.id)?.reason || why
    if (e.unit_id !== unit.id) continue
    const row = (text: string, why?: string | null) => rows.push({ seq: e.seq, ts: e.ts, text, why })
    if (e.type === 'budget_allocated') {
      row(`+${bundle(e.amount)} from ${name(e.from_unit_id)}`, why)
      why = ''
    } else if (e.type === 'shortage_accepted') row('You chose to go on without enough')
    else if (e.type === 'reserve_drawn') row(`+${bundle(e.amount)} from ${name(e.from_unit_id)}`, e.reason)
    else if (e.type === 'budget_topped_up') row(`+${bundle(e.amount)} added to the project`, e.reason || (e.change_request_id ? 'for a change request' : ''))
    else if (e.type === 'budget_returned') row(`−${bundle({ ...e.amount, seconds: 0 })} back to ${name(e.to_unit_id)}`)
    else if (e.type === 'budget_requested') row(`Asked for ${bundle(e.amount)} more`, e.reason)
    else if (e.type === 'budget_request_decided') row(e.granted ? `Request granted: ${bundle(e.granted)}` : 'Request refused', e.reason)
    else if (e.type === 'estimate_recorded') row(`${e.revises ? 'New estimate' : 'Estimated'}: ${bundle(e.estimate.expected)}`, e.reason)
  }
  if (!rows.length) return null
  return (
    <Disclosure summaryClassName="text-muted-foreground" summary={`How it changed (${rows.length})`} testId="funding-changes">
      <ol className="space-y-1.5">
        {rows.reverse().map((r) => (
          <li key={r.seq} className="flex gap-2">
            <div className="min-w-0 flex-1">
              <div className="tabular">{r.text}</div>
              {r.why && <div className="text-muted-foreground">{r.why}</div>}
            </div>
            <span className="tabular shrink-0 text-[10.5px] text-faint">+{since(events[0].ts, r.ts) || '0s'}</span>
          </li>
        ))}
      </ol>
    </Disclosure>
  )
}
