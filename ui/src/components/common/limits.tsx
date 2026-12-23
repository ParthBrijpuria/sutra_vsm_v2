import type { AcceptanceCriterion, BudgetBundle, Limit, SplitWeighing } from '@/contracts/types'
import type { LimitReportModel, SutraState, UnitModel } from '@/model/state'
import { LIMIT_LABEL, REMEDY_LABEL } from '@/model/labels'
import { Section } from '@/components/common/bits'
import { duration, money, plural } from '@/lib/format'
import { criterionTitle } from '@/lib/short'

type Row = [label: string, text: string | null | undefined | false]

function Rows({ rows }: { rows: Row[] }) {
  const shown = rows.filter(([, v]) => v)
  if (!shown.length) return null
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
      {shown.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="min-w-0 break-words">{v}</dd>
        </div>
      ))}
    </dl>
  )
}

/** The requirements a limit puts at risk: their titles, or its own words before there is a contract. */
const atRisk = (l: Limit, criteria: AcceptanceCriterion[]) =>
  (l.threatens ?? [])
    .map((t) => {
      const c = criteria.find((x) => x.id === t)
      return c ? criterionTitle(c) : t.includes(' ') && t // a bare id of another contract says nothing to a person
    })
    .filter(Boolean)
    .join('; ')

/** "Too much work for one worker: twelve topics, each with its own sources." */
export function LimitText({ limit, criteria = [] }: { limit: Limit; criteria?: AcceptanceCriterion[] }) {
  const risk = atRisk(limit, criteria)
  return (
    <p>
      <span className="font-medium text-foreground">{LIMIT_LABEL[limit.kind]}:</span> {limit.evidence}
      {risk && ` At risk: ${risk}`}
    </p>
  )
}

/** One worker beside the split: cost and time, then what the split adds and buys. */
export function Comparison({ weighing: w, settled }: { weighing: SplitWeighing; settled?: string }) {
  const { alone, divided } = w
  const time = (b: BudgetBundle) => (b.seconds ? duration(b.seconds) : '–')
  return (
    <div className="space-y-2 text-[12.5px] text-foreground" data-testid="comparison">
      {alone && divided && (
        <table className="tabular w-full text-left">
          <thead className="text-[11px] text-muted-foreground">
            <tr>
              <td />
              <th scope="col" className="font-normal">One worker</th>
              <th scope="col" className="font-normal">Split</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row" className="font-normal text-muted-foreground">Cost</th>
              <td>{money(alone.cost_usd)}</td>
              <td>{money(divided.cost_usd)}</td>
            </tr>
            <tr>
              <th scope="row" className="font-normal text-muted-foreground">Time</th>
              <td>{time(alone)}</td>
              <td>{time(divided)}</td>
            </tr>
          </tbody>
        </table>
      )}
      <Rows
        rows={[
          ['Splitting adds', !!w.extra_calls && `${plural(w.extra_calls, 'step')} to plan, check and join`],
          ['It buys', w.buys],
          ['Already settled', settled],
          ['Left to do', w.left],
        ]}
      />
    </div>
  )
}

/** Every limit a worker reported, newest first; nothing when it reported none. */
export function LimitReports({ state, unit }: { state: SutraState; unit: UnitModel }) {
  if (!unit.limitReports.length) return null
  return (
    <Section title="What stopped this worker">
      {unit.limitReports.toReversed().map((r) => (
        <LimitReport
          key={r.event.report_id}
          report={r}
          criteria={unit.contract?.acceptance ?? []}
          waitsFor={`the Manager of ${unit.parentId ? (state.units[unit.parentId]?.title ?? 'the unit above') : unit.title}`}
          stopped={unit.cancelled || unit.failed || unit.state === 'final'}
        />
      ))}
    </Section>
  )
}

/** What a worker says stops it, and what was done about it. */
function LimitReport({ report: { event: e, decision: d }, criteria, waitsFor, stopped }: { report: LimitReportModel; criteria: AcceptanceCriterion[]; waitsFor: string; stopped: boolean }) {
  const f = e.facts
  const facts = [
    !!f?.context_window && `memory ${Math.round((100 * (f.context_used ?? 0)) / f.context_window)}% full`,
    !!f?.failed_checks && `${plural(f.failed_checks, 'failed check')} in a row`,
    !!f?.files && `${plural(f.files, 'file')} made`,
    !!f?.spent?.cost_usd && `${money(f.spent.cost_usd)} spent${f.expected ? ` of ${money(f.expected.cost_usd)} expected` : ''}`,
  ].filter(Boolean)
  return (
    <div className="space-y-2 rounded-lg border px-3 py-2.5 text-[12.5px]" data-testid="limit-report">
      <p className="font-medium">{LIMIT_LABEL[e.limit.kind]}</p>
      <Rows
        rows={[
          ['What shows it', e.limit.evidence],
          ['At risk', atRisk(e.limit, criteria)],
          ['Done', e.done],
          ['Left to do', e.left],
          ['Already tried', e.tried],
          ['So far', facts.join(' · ')],
        ]}
      />
      {d ? (
        <div className="space-y-1 border-t pt-2">
          <p className="font-medium">Decision: {REMEDY_LABEL[d.remedy].toLowerCase()}</p>
          <p className="text-muted-foreground">{d.reason}</p>
          <Rows rows={[['Advice', d.guidance]]} />
        </div>
      ) : (
        <p className="text-blocked">{stopped ? 'It ended before anyone decided.' : `Waiting for ${waitsFor} to decide what to do.`}</p>
      )}
    </div>
  )
}
