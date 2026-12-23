import { GitFork } from 'lucide-react'
import type { SutraState, UnitModel } from '@/model/state'
import { cn } from '@/lib/utils'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'

type Split = UnitModel['splits'][number]

/** One split: what was proposed, how well one worker would have fitted, and S3's verdict (v0.1 runs: eight scores). */
export function SplitBody({ unit, split }: { unit: UnitModel; split: Split }) {
  const a = unit.analysis
  const v = split.verdict
  return (
    <div className="space-y-3 text-[12.5px]" data-testid="split-card">
      <div>
        <div className="text-[11px] text-muted-foreground">Proposed{split.midWork ? ' mid-work' : ''} · split by: {split.proposal.driver}</div>
        <div className="mt-0.5 font-medium">{split.proposal.children.map((c) => c.title).join(' · ')}</div>
        <p className="mt-1 text-muted-foreground">{split.proposal.reason}</p>
      </div>
      {a && (a.activities.length > 0 || a.notes) && (
        <div className="space-y-1 rounded-lg bg-subtle/60 px-3 py-2">
          <div className="text-[11px] font-medium text-muted-foreground">S4's analysis</div>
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
            S3's verdict: <span className={cn('font-medium', split.verdict.verdict === 'approve' ? 'text-final' : 'text-blocked')}>{split.verdict.verdict}</span>
            {split.decidedBy && <span className="text-muted-foreground"> · by {split.decidedBy}</span>}
          </div>
          <p className="text-muted-foreground">{split.verdict.reason}</p>
          {v?.fit && <p className="text-muted-foreground">One unit alone: {v.fit.chance}% chance of doing it well. {v.fit.reason}</p>}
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
        <p className="text-muted-foreground">S3 hasn't decided on this split yet.</p>
      )}
    </div>
  )
}

/** "split ×N · why?" on a unit that split (docs/observer.md 7). */
export function SplitBadge({ state, unitId, onOpen, className }: { state: SutraState; unitId: string; onOpen: () => void; className?: string }) {
  const u = state.units[unitId]
  const n = u?.children.length ?? 0
  if (!u || !u.splits.length || !n) return null
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation()
        onOpen()
      }}
      className={cn('nodrag nopan inline-flex items-center gap-1 rounded-full border border-working/35 bg-panel/90 px-2 py-0.5 text-[11px] text-working shadow-xs backdrop-blur hover:border-working/60', className)}
      data-testid="split-badge"
      title={`Why ${u.title} split into ${n}`}
    >
      <GitFork className="size-3" />
      split ×{n} · why?
    </button>
  )
}

export function SplitDialog({ state, unitId, onClose }: { state: SutraState; unitId: string | null; onClose: () => void }) {
  const u = unitId ? state.units[unitId] : null
  return (
    <Dialog open={!!u} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[86vh] overflow-y-auto sm:max-w-[560px]">
        {u && (
          <>
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                <GitFork className="size-4 text-working" /> Why {u.title} split
              </DialogTitle>
              <DialogDescription>
                {u.splits.length === 1 ? 'One split' : `${u.splits.length} splits`} into {u.children.length} units.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-5">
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
