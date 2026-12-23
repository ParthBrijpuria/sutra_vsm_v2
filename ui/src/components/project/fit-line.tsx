import type { ReactNode } from 'react'
import { GitFork, UserRound } from 'lucide-react'
import type { AcceptanceCriterion, BudgetBundle, Fit, Limit, Remedy, S4Analysis, SplitProposal, SplitWeighing } from '@/contracts/types'
import type { SutraState } from '@/model/state'
import { LIMIT_LABEL, REMEDY_LABEL } from '@/model/labels'
import { cn } from '@/lib/utils'
import { duration, money } from '@/lib/format'
import { firstSentence } from '@/lib/short'
import { Comparison, LimitText } from '@/components/common/limits'
import { Disclosure, MoreText } from '@/components/ui/disclosure'

export interface Why {
  split: boolean
  /** The axis the work differs along most ("audience"). */
  axis: string
  fit: Fit | null
  /** Why these units, when the work was split. */
  reason: string
  order: string
  /** The user said how to divide the work. */
  asked?: boolean
  /** What the decision rests on. Null in old logs: there the percentage decided. */
  basis: Basis | null
  /** The unit's requirements, to name the ones a limit puts at risk. */
  criteria: AcceptanceCriterion[]
}

export interface Basis {
  limits: Limit[]
  remedy: Remedy | null
  weighing: SplitWeighing | null
  settled: string
  /** What one worker needs for the whole job. */
  alone: BudgetBundle | null
}

/** What a decision to split or not rests on; null when the log is from before it was recorded. */
export function basisOf(analysis: S4Analysis | null | undefined, proposal: SplitProposal | null | undefined, weighing: SplitWeighing | null | undefined): Basis | null {
  const limits = proposal?.limit ? [proposal.limit] : (analysis?.limits ?? [])
  if (!limits.length && !analysis?.remedy && !weighing) return null
  return { limits, remedy: analysis?.remedy ?? null, weighing: weighing ?? null, settled: proposal?.settled ?? '', alone: analysis?.alone?.expected ?? null }
}

/** Why a unit's work is one job or several: what stops one worker, and S3's reason. Null when nobody judged it. */
export function whyOf(state: SutraState, unitId: string): Why | null {
  const u = state.units[unitId]
  const sp = u?.splits.findLast((s) => s.verdict && s.verdict.verdict !== 'reject')
  if (sp) {
    const p = sp.verdict!.counter ?? sp.proposal
    return { split: true, axis: sp.verdict!.axis || p.driver, fit: sp.verdict!.fit ?? null, reason: sp.verdict!.reason, order: p.order ?? '', basis: basisOf(null, p.limit ? p : sp.proposal, sp.weighing), criteria: u.contract?.acceptance ?? [] }
  }
  const { analysis, structure, decision, weighing } = state.intake
  if (!analysis || (u && u.parentId !== null)) return null
  // The user may have changed the structure at the approval: what was built is what counts.
  const split = decision?.approved && u ? u.children.length > 0 : !!structure
  const axis = (structure?.driver || analysis.axes?.[0]?.name) ?? ''
  const basis = basisOf(analysis, structure, weighing)
  if (!analysis.fit && !basis && !(split && axis)) return null
  return { split, axis, fit: analysis.fit ?? null, reason: split ? (structure?.reason ?? '') : '', order: split ? (structure?.order ?? '') : '', asked: split && !!state.intake.identity?.user_structure?.stated, basis, criteria: state.intake.contract?.acceptance ?? [] }
}

/** Why in a few words, for the diagram: "one worker takes too long". */
export function shortWhy({ split, asked, basis: b }: Why): string {
  if (asked) return 'as you asked'
  if (!b) return ''
  if (split) return b.limits.length ? LIMIT_LABEL[b.limits[0].kind].toLowerCase() : ''
  if (b.weighing) return b.weighing.divide ? 'you chose this' : "splitting isn't worth it"
  return b.limits.length ? '' : 'nothing stops it from doing it all'
}

/** "Split by craft. Too much work for one worker: …", or for an old log "Split by country. One unit alone: 45% chance …" */
export function FitLine({ why, compact, className }: { why: Why; compact?: boolean; className?: string }) {
  const Icon = why.split ? GitFork : UserRound
  const axis = why.axis.replace(/_/g, ' ').toLowerCase()
  const units = why.reason && `Why these units: ${firstSentence(why.reason, 180)}`
  const order = why.order && `Order: ${why.order}`
  const b = why.basis
  return (
    <div className={cn('flex gap-2 text-[12.5px] leading-snug text-muted-foreground', className)} data-testid="fit-line">
      <Icon className="mt-[2px] size-3.5 shrink-0" aria-hidden />
      <div className="min-w-0 flex-1 space-y-1">
        <p>
          <span className="font-medium text-foreground">
            {why.split ? (why.asked ? 'Split as you asked' : axis ? `Split by ${axis}` : 'Split') : b ? 'One worker does it' : 'One unit does it'}
          </span>
          {b && !b.limits.length && !why.split && ' · nothing stops one worker from doing it all'}
          {b?.weighing && b.weighing.divide !== why.split && !why.asked && ' · you chose this'}
          {!b && why.fit && (
            <>
              {' · '}
              {why.split && 'one unit alone has a '}
              <span className="tabular text-foreground">{why.fit.chance}%</span> chance of doing this well{!why.split && ' alone'}
            </>
          )}
          {!b && !why.split && axis && ` · what matters most: ${axis}`}
        </p>
        {b ? <BasisText why={why} basis={b} compact={compact} /> : why.fit?.reason && <p>{why.fit.reason}</p>}
        {compact ? (
          <p className="truncate" title={[why.reason, order].filter(Boolean).join('\n')}>{[units, order].filter(Boolean).join(' · ')}</p>
        ) : (
          <>
            {why.reason && <p title={why.reason}><Label>Why these units:</Label> {firstSentence(why.reason, 180)}</p>}
            {why.order && <p><Label>Order:</Label> {why.order}</p>}
          </>
        )}
      </div>
    </div>
  )
}

const Label = ({ children }: { children: ReactNode }) => <span className="font-medium text-foreground">{children}</span>

const price = (b: BudgetBundle) => [money(b.cost_usd), b.seconds && duration(b.seconds)].filter(Boolean).join(', ')

function BasisText({ why, basis: b, compact }: { why: Why; basis: Basis; compact?: boolean }) {
  const w = b.weighing
  // "Split the work" says nothing new on a split, and is wrong when comparing the two ended with one worker.
  const fix = b.remedy && b.remedy !== 'go_on' && b.remedy !== 'split' && `What helps most simply: ${REMEDY_LABEL[b.remedy].toLowerCase()}.`
  const limits = b.limits.map((l) => <LimitText key={l.kind + l.evidence} limit={l} criteria={why.criteria} />)
  const numbers = w?.alone && w.divided && `One worker: ${price(w.alone)}. Split: ${price(w.divided)}.`
  // One worker after all: why comes first, then what had raised the question.
  const against = !!w && !w.divide && !why.split
  const alone = !w && !why.split && b.alone && `One worker needs about ${[b.alone.seconds && duration(b.alone.seconds), money(b.alone.cost_usd)].filter(Boolean).join(' and ')}.`
  if (compact) return against ? <p className="line-clamp-2">{w.reason}</p> : limits.length ? <div className="line-clamp-2">{limits[0]}</div> : null
  return (
    <>
      {!against && limits}
      {alone && <p>{alone}</p>}
      {fix && <p>{fix}</p>}
      {w && (
        <Disclosure summary={<><Label>{w.divide ? 'Worth splitting' : 'Not worth splitting'}:</Label> {w.reason}{numbers && <span className="tabular block">{numbers}</span>}</>} testId="weighing">
          <Comparison weighing={w} />
        </Disclosure>
      )}
      {against && limits.length > 0 && <div>Splitting was considered because of this. {limits}</div>}
      {b.settled && (
        <div data-testid="settled">
          <Label>Settled for everyone first:</Label>
          <MoreText text={b.settled} />
        </div>
      )}
      {why.fit && <Difficulty fit={why.fit} />}
    </>
  )
}

/** How hard the job is for one worker: a side note, it decided nothing. */
export function Difficulty({ fit }: { fit: Fit }) {
  return (
    <p className="text-[11px] text-faint">
      Difficulty: {fit.chance}% chance that one worker gets it all right. {fit.reason}
    </p>
  )
}
