import { useMemo, useState } from 'react'
import { ChevronRight, X } from 'lucide-react'
import type { Role } from '@/contracts/types'
import type { SutraEvent } from '@/model/events'
import type { SutraState } from '@/model/state'
import { describe } from '@/model/labels'
import { ROLE_INFO, callsOf, roleView, type RoleCall } from '@/model/vsm'
import { clock, money } from '@/lib/format'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Empty } from '@/components/common/bits'
import { TONE_DOT } from './timeline'

/**
 * A role's panel (decision 14): the role's calls in this unit. Each call lists the events it
 * produced. Streamed steps, the transcript, the role's instructions and the message sent come
 * once the server provides them (docs/vsm-view.md, stage d); this reads only the event log.
 */
export function RolePanel({
  state,
  events,
  unitId,
  role,
  onClose,
  onUnit,
}: {
  state: SutraState
  events: readonly SutraEvent[]
  unitId: string
  role: Role
  onClose: () => void
  onUnit: () => void
}) {
  const info = ROLE_INFO[role]
  const unit = state.units[unitId]
  const v = roleView(state, unitId, role)
  const calls = useMemo(() => callsOf(events, state.count, unitId, role), [events, state.count, unitId, role])
  const status = v.dormant
    ? 'Nothing to coordinate: this unit has no child units.'
    : v.status === 'working'
      ? `Working: ${v.call?.purpose}`
      : v.status === 'waiting'
        ? `Waiting on you: ${v.waitingFor}`
        : v.status === 'finished'
          ? `Just finished: ${v.outcome?.text}`
          : 'Idle'
  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="role-panel" data-role={role}>
      <header className="shrink-0 space-y-2 border-b px-4 py-3.5">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <button type="button" className="text-[11px] text-muted-foreground hover:text-foreground hover:underline" onClick={onUnit}>
              {unit?.title ?? unitId}
            </button>
            <h2 className="mt-0.5 flex items-baseline gap-2 text-[16px] font-semibold tracking-[-0.01em]">
              {info.name}
              <span className="font-mono text-[11px] font-normal text-faint">{info.code}</span>
            </h2>
          </div>
          <Button variant="ghost" size="icon-sm" onClick={onClose} aria-label="Close role panel">
            <X />
          </Button>
        </div>
        <p className="text-[12.5px] text-muted-foreground">{info.purpose}</p>
        <p className="text-[12.5px]">{status}</p>
      </header>
      <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto">
        {calls.length === 0 ? (
          <Empty>{info.name} hasn't made any calls in {unit?.title ?? 'this unit'} yet.</Empty>
        ) : (
          <ol className="space-y-2 p-4">
            {calls.map((c) => (
              <CallRow key={c.callId} call={c} state={state} />
            ))}
          </ol>
        )}
      </div>
    </div>
  )
}

function CallRow({ call, state }: { call: RoleCall; state: SutraState }) {
  const [open, setOpen] = useState(false)
  const f = call.finished
  const shown = call.produced.map((e) => ({ e, d: describe(e, state) })).filter((x) => !x.d.quiet)
  return (
    <li className="rounded-xl border" data-testid="role-call">
      <button type="button" className="flex w-full items-start gap-2 px-3 py-2.5 text-left" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <ChevronRight className={cn('mt-0.5 size-3.5 shrink-0 text-muted-foreground transition-transform', open && 'rotate-90')} />
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <span className="truncate text-[13px] font-medium">{call.purpose}</span>
            <span className={cn('ml-auto shrink-0 text-[11px]', !f ? 'text-working' : f.ok ? 'text-final' : 'text-failed')}>{!f ? 'running' : f.ok ? 'ok' : 'failed'}</span>
          </div>
          <div className="tabular mt-0.5 text-[11px] text-muted-foreground">
            {clock(call.startedTs)}
            {f && ` · ${Math.round(f.durationMs / 1000)}s · ${f.turns} turns · ${money(f.costUsd)}`} · {call.model}
          </div>
          {f && !f.ok && f.error && <p className="mt-1 text-[12px] text-failed">{f.error}</p>}
        </div>
      </button>
      {open && (
        <div className="space-y-2 border-t px-3 py-2.5">
          <div className="text-[11px] font-medium text-muted-foreground">Events</div>
          {shown.length === 0 ? (
            <p className="text-[12px] text-faint">No events from this call.</p>
          ) : (
            <ul className="space-y-1">
              {shown.map(({ e, d }) => (
                <li key={e.seq} className="flex gap-2 text-[12px] leading-relaxed">
                  <span className={cn('mt-[7px] size-1.5 shrink-0 rounded-full', TONE_DOT[d.tone])} />
                  <span className="min-w-0">{d.text}</span>
                </li>
              ))}
            </ul>
          )}
          <p className="text-[11px] text-faint">Live steps, the transcript, the instructions and the message sent show here once Sutra streams them.</p>
        </div>
      )}
    </li>
  )
}
