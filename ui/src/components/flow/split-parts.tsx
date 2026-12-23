import { Check, Circle, GitFork, LoaderCircle, X } from 'lucide-react'
import type { RoleSplitView, SplitPart } from '@/model/role-split'
import { cn } from '@/lib/utils'

const ICON = { waiting: Circle, running: LoaderCircle, done: Check, failed: X }
const TONE = { waiting: 'text-faint', running: 'text-working animate-spin', done: 'text-final', failed: 'text-failed' }

/** Inside the step of a role that split its own decision: the axis, why, and its parts side by side (nested if one split again). */
export function SplitParts({ split, onPart }: { split: RoleSplitView; onPart: (callId: string) => void }) {
  return (
    <div className="space-y-1 border-t px-2.5 py-1.5" data-testid="split-parts">
      <p className="text-[11px] leading-snug text-muted-foreground">
        <span className="font-medium text-foreground">By {split.axis.toLowerCase()}</span> · {split.parts.length} parts at the same time
        {split.reason && <span className="block">{split.reason}</span>}
      </p>
      <Parts split={split} onPart={onPart} />
    </div>
  )
}

function Parts({ split, onPart }: { split: RoleSplitView; onPart: (callId: string) => void }) {
  return (
    <ul className="space-y-0.5">
      {split.parts.map((p, i) => (
        <Part key={i} part={p} onPart={onPart} />
      ))}
    </ul>
  )
}

function Part({ part, onPart }: { part: SplitPart; onPart: (callId: string) => void }) {
  const Icon = ICON[part.state]
  return (
    <li>
      <button
        type="button"
        disabled={!part.callId}
        onClick={() => part.callId && onPart(part.callId)}
        title={part.brief}
        aria-label={`${part.title}: ${part.state}`}
        className="flex w-full min-w-0 items-center gap-1.5 rounded bg-subtle px-1.5 py-1 text-left text-[11px] leading-snug enabled:hover:bg-accent"
      >
        <Icon className={cn('size-3 shrink-0', TONE[part.state])} aria-hidden />
        <span className="line-clamp-2 min-w-0 flex-1 break-words hyphens-auto">{part.title}</span>
        <span className="tabular shrink-0 text-[10px] text-faint">{part.ms !== null && part.state !== 'running' ? seconds(part.ms) : part.state}</span>
      </button>
      {part.split && (
        <div className="mt-0.5 ml-2 border-l pl-2">
          <p className="flex items-center gap-1 py-0.5 text-[10.5px] text-muted-foreground" title={part.split.reason}>
            <GitFork className="size-2.5 shrink-0 text-working" aria-hidden /> Split again by {part.split.axis.toLowerCase()}
          </p>
          <Parts split={part.split} onPart={onPart} />
        </div>
      )}
    </li>
  )
}

const seconds = (ms: number) => (ms < 60_000 ? `${Math.max(1, Math.round(ms / 1000))} s` : `${Math.round(ms / 60_000)} min`)
