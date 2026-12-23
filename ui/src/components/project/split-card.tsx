import { GitFork, UserRound } from 'lucide-react'
import type { SutraState, UnitModel } from '@/model/state'
import { cn } from '@/lib/utils'
import { Comparison, LimitText } from '@/components/common/limits'
import { basisOf, Difficulty, FitLine, shortWhy, whyOf } from './fit-line'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'

type Split = UnitModel['splits'][number]

const VERDICT = { approve: 'Approved', counter: 'Approved with changes', reject: 'Not split: the worker goes on alone' }

/** One split: what was proposed, what stops one worker, the comparison and the verdict (old runs: the percentage; v0.1: eight scores). */
export function SplitBody({ unit, split }: { unit: UnitModel; split: Split }) {
  const a = unit.analysis
  const v = split.verdict
  // A unit's analysis can be about a later change, so only the proposal and the comparison say that this split is new.
  const b = basisOf(null, split.proposal, split.weighing)
  const old = !b && !a?.remedy
  return (
    <div className="space-y-3 text-[12.5px]" data-testid="split-card">
      <div>
        <div className="text-[11px] text-muted-foreground">Proposed{split.midWork ? ' while working' : ''} · split by: {split.proposal.driver}</div>
        <div className="mt-0.5 font-medium">{split.proposal.children.map((c) => c.title).join(' · ')}</div>
        <p className="mt-1 text-muted-foreground">{split.proposal.reason}</p>
      </div>
      {b && (
        <div className="space-y-2 text-muted-foreground">
          {b.limits.map((l) => <LimitText key={l.kind} limit={l} criteria={unit.contract?.acceptance} />)}
          {b.weighing ? <div className="rounded-lg border px-3 py-2.5"><Comparison weighing={b.weighing} settled={b.settled} /></div> : b.settled && <p>Already settled: {b.settled}</p>}
          {b.weighing && <p>{b.weighing.divide ? 'Worth splitting' : 'Not worth splitting'}: {b.weighing.reason}</p>}
        </div>
      )}
      {a && (a.activities.length > 0 || a.notes) && (
        <div className="space-y-1 rounded-lg bg-subtle/60 px-3 py-2">
          <div className="text-[11px] font-medium text-muted-foreground">{old ? "S4's analysis" : 'What the work involves'}</div>
          {a.activities.length > 0 && (
            <ul className="list-disc space-y-0.5 pl-4 text-[12px] marker:text-faint">
              {a.activities.map((x) => (
                <li key={x.name}>
                  <span className="font-medium">{x.name}</span>
                  {x.description && <span className="text-muted-foreground">: {x.description}</span>}
                </li>
              ))}
            </ul>
          )}
          {!!a.axes?.length && <div className="text-[11.5px] text-muted-foreground">Differs by: {a.axes.map((x) => x.name).join(', ')}</div>}
          {a.notes && <p className="text-[12px] text-muted-foreground">{a.notes}</p>}
        </div>
      )}
      {split.verdict ? (
        <div className="space-y-2">
          <div>
            {old && "S3's verdict: "}
            <span className={cn('font-medium', split.verdict.verdict === 'approve' ? 'text-final' : 'text-blocked')}>{split.verdict.again ? 'Sent back: the plan needs a correction' : old ? split.verdict.verdict : VERDICT[split.verdict.verdict]}</span>
            {old && split.decidedBy && <span className="text-muted-foreground"> · by {split.decidedBy}</span>}
          </div>
          {/* A split weighed as not worth it was refused for that reason, shown above. */}
          {b?.weighing?.divide !== false && <p className="text-muted-foreground">{split.verdict.reason}</p>}
          {!old && v?.fit && <Difficulty fit={v.fit} />}
          {old && v?.fit && <p className="text-muted-foreground">One unit alone: {v.fit.chance}% chance of doing it well. {v.fit.reason}</p>}
          <div className="grid grid-cols-2 gap-x-5 gap-y-1.5">
            {(split.verdict.scores ?? []).map((sc) => (
              <div key={sc.factor} className="flex items-center gap-2 text-[11.5px]" title={sc.note}>
                <span className="flex-1 truncate text-muted-foreground">{sc.factor.replace(/_/g, ' ')}</span>
                <span className="flex gap-[2px]" aria-label={`${sc.score} of 5`}>
                  {[1, 2, 3, 4, 5].map((n) => (
                    <span key={n} className={cn('h-1.5 w-2.5 rounded-sm', n <= sc.score ? 'bg-foreground/60' : 'bg-subtle')} />
                  ))}
                </span>
              </div>
            ))}
          </div>
        </div>
      ) : (
        <p className="text-muted-foreground">{old ? "S3 hasn't decided on this split yet." : 'Not decided yet.'}</p>
      )}
    </div>
  )
}

/** "split ×N · why?" on a unit that split (docs/observer.md 7); with `full`, also on one worker, and the reason in short. */
export function SplitBadge({ state, unitId, onOpen, full, className }: { state: SutraState; unitId: string; onOpen: () => void; full?: boolean; className?: string }) {
  const u = state.units[unitId]
  const n = u?.children.length ?? 0
  const why = full && u ? whyOf(state, unitId) : null
  const last = u?.splits.at(-1)
  const refused = full && !n && last?.verdict?.verdict === 'reject'
  if (!u || (!why && !refused && !(u.splits.length && n))) return null
  const reason = refused ? (last.verdict?.again ? 'its split plan was sent back' : last.weighing?.divide === false ? "splitting isn't worth it" : 'a split was refused') : why && shortWhy(why)
  const Icon = n ? GitFork : UserRound
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation()
        onOpen()
      }}
      className={cn('nodrag nopan inline-flex items-center gap-1 rounded-full border border-working/35 bg-panel/90 px-2 py-0.5 text-[11px] text-working shadow-xs backdrop-blur hover:border-working/60', className)}
      data-testid="split-badge"
      title={n ? `Why ${u.title} split into ${n}` : 'Why one worker does it'}
    >
      <Icon className="size-3 shrink-0" />
      <span className="truncate">
        {n ? `split ×${n}` : 'one worker'}
        {reason && `: ${reason}`} · why?
      </span>
    </button>
  )
}

export function SplitDialog({ state, unitId, onClose }: { state: SutraState; unitId: string | null; onClose: () => void }) {
  const u = unitId ? state.units[unitId] : null
  // The first structure was decided before any unit proposed a split.
  const why = u && !u.splits.length ? whyOf(state, u.id) : null
  const n = u?.children.length ?? 0
  return (
    <Dialog open={!!u} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[86vh] overflow-y-auto sm:max-w-[560px]">
        {u && (
          <>
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                {n ? <GitFork className="size-4 text-working" /> : <UserRound className="size-4 text-working" />} {n ? `Why ${u.title} split` : 'Why one worker does it'}
              </DialogTitle>
              <DialogDescription>
                {why ? 'Decided before the work started.' : !n ? (u.splits.at(-1)?.verdict?.again ? 'Its split plan was sent back to be corrected.' : 'A split was considered and not done.') : `${u.splits.length === 1 ? 'One split' : `${u.splits.length} splits`} into ${n} units.`}
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-5">
              {why && <FitLine why={why} />}
              {u.splits.map((sp) => (
                <SplitBody key={sp.seq} unit={u} split={sp} />
              ))}
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
