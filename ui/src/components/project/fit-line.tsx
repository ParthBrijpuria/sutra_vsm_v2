import { GitFork, UserRound } from 'lucide-react'
import type { Fit } from '@/contracts/types'
import type { SutraState } from '@/model/state'
import { cn } from '@/lib/utils'
import { firstSentence } from '@/lib/short'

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
}

/** Why a unit's work is one job or several: S4's estimate and S3's reason. Null when nobody judged it. */
export function whyOf(state: SutraState, unitId: string): Why | null {
  const u = state.units[unitId]
  const sp = u?.splits.findLast((s) => s.verdict && s.verdict.verdict !== 'reject')
  if (sp) {
    const p = sp.verdict!.counter ?? sp.proposal
    return { split: true, axis: sp.verdict!.axis || p.driver, fit: sp.verdict!.fit ?? null, reason: sp.verdict!.reason, order: p.order ?? '' }
  }
  const { analysis, structure, decision } = state.intake
  if (!analysis || (u && u.parentId !== null)) return null
  // The user may have changed the structure at the approval: what was built is what counts.
  const split = decision?.approved && u ? u.children.length > 0 : !!structure
  const axis = (structure?.driver || analysis.axes?.[0]?.name) ?? ''
  if (!analysis.fit && !(split && axis)) return null
  return { split, axis, fit: analysis.fit ?? null, reason: split ? (structure?.reason ?? '') : '', order: split ? (structure?.order ?? '') : '', asked: split && !!state.intake.identity?.user_structure?.stated }
}

/** "Split by country. One unit alone: 45% chance of doing this well. Six countries are too much to hold at once." */
export function FitLine({ why, compact, className }: { why: Why; compact?: boolean; className?: string }) {
  const Icon = why.split ? GitFork : UserRound
  const axis = why.axis.replace(/_/g, ' ').toLowerCase()
  const units = why.reason && `Why these units: ${firstSentence(why.reason, 180)}`
  const order = why.order && `Order: ${why.order}`
  return (
    <div className={cn('flex gap-2 text-[12.5px] leading-snug text-muted-foreground', className)} data-testid="fit-line">
      <Icon className="mt-[2px] size-3.5 shrink-0" aria-hidden />
      <div className="min-w-0 space-y-0.5">
        <p>
          <span className="font-medium text-foreground">
            {why.split ? (why.asked ? 'Split as you asked' : axis ? `Split by ${axis}` : 'Split') : 'One unit does it'}
          </span>
          {why.fit && (
            <>
              {' · '}
              {why.split && 'one unit alone has a '}
              <span className="tabular text-foreground">{why.fit.chance}%</span> chance of doing this well{!why.split && ' alone'}
            </>
          )}
          {!why.split && axis && ` · what matters most: ${axis}`}
        </p>
        {why.fit?.reason && <p>{why.fit.reason}</p>}
        {compact ? (
          <p className="truncate" title={[why.reason, order].filter(Boolean).join('\n')}>{[units, order].filter(Boolean).join(' · ')}</p>
        ) : (
          <>
            {units && <p title={why.reason}>{units}</p>}
            {order && <p>{order}</p>}
          </>
        )}
      </div>
    </div>
  )
}
