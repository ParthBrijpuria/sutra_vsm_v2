import type { ReactNode } from 'react'
import { Loader2, Workflow, Network, PanelRightClose, PanelRightOpen } from 'lucide-react'
import type { SutraEvent } from '@/model/events'
import type { SutraState } from '@/model/state'
import { setObserverUi, useObserverUi, type CanvasMode } from '@/model/observer-ui'
import { money } from '@/lib/format'
import { cn } from '@/lib/utils'
import { getStore } from '@/store/store'
import type { FlowData, FlowStep } from '@/source/types'
import { FlowLanes } from './flow-view'
import { unitCode } from '@/model/unit-code'
import { FitLine, whyOf } from '@/components/project/fit-line'

/** VSM | Flow (docs/observer.md 1), over the canvas in both modes. */
export function ModeSwitch({ projectId, className }: { projectId: string; className?: string }) {
  const { mode } = useObserverUi(projectId)
  const item = (m: CanvasMode, label: string, Icon: typeof Network) => (
    <button
      type="button"
      role="radio"
      aria-checked={mode === m}
      onClick={() => setObserverUi(projectId, { mode: m })}
      className={cn(
        'flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[12.5px] transition-colors',
        mode === m ? 'bg-card font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground',
      )}
      data-testid={`mode-${m}`}
    >
      <Icon className="size-3.5" />
      {label}
    </button>
  )
  return (
    <div role="radiogroup" aria-label="Canvas view" className={cn('flex rounded-lg border bg-subtle/90 p-0.5 shadow-xs backdrop-blur', className)}>
      {item('vsm', 'VSM', Network)}
      {item('flow', 'Flow', Workflow)}
    </div>
  )
}

export function MeterChip({ flow, projectId, onRaised }: { flow: FlowData; projectId: string; onRaised: () => void }) {
  const m = flow.meter
  const pct = Math.min(100, (m.spent_usd / Math.max(0.01, m.cap_usd)) * 100)
  return (
    <div className="flex items-center gap-2 rounded-lg border bg-panel/90 px-2.5 py-1 text-[11.5px] shadow-xs backdrop-blur" data-testid="observer-meter" title="What the observer has spent on captions, summaries and answers. It never touches the project's budget.">
      <span className="text-muted-foreground">Observer</span>
      <span className="tabular font-medium">
        {money(m.spent_usd)} <span className="font-normal text-faint">/ {money(m.cap_usd)}</span>
      </span>
      <span className="h-1 w-12 overflow-hidden rounded-full bg-subtle">
        <span className={cn('block h-full rounded-full', m.capped ? 'bg-blocked' : 'bg-foreground/40')} style={{ width: `${pct}%` }} />
      </span>
      {m.capped && (
        <button
          type="button"
          className="rounded-md border bg-card px-1.5 py-0.5 font-medium text-foreground hover:border-foreground/30"
          onClick={() => void getStore().source.observerRaiseCap(projectId, 1).then(onRaised)}
          data-testid="raise-cap"
        >
          Raise cap +$1
        </button>
      )}
    </div>
  )
}

/** The Flow canvas: path and switch, the meter, lane chips, Show all, then the lanes. */
export function FlowCanvas({
  flow,
  error,
  state,
  at,
  events,
  projectId,
  crumbs,
  title,
  onStep,
  onDrill,
  onRefresh,
  panelOpen,
  onPanel,
}: {
  flow: FlowData | null
  error: string | null
  state: SutraState
  /** The unit this flow is of. */
  at: string
  events: readonly SutraEvent[]
  projectId: string
  crumbs: ReactNode
  title: ReactNode
  onStep: (s: FlowStep) => void
  onDrill: (unitId: string) => void
  onRefresh: () => void
  panelOpen: boolean
  onPanel: () => void
}) {
  const ui = useObserverUi(projectId)
  // A unit's chip: its VSM code, then its name cut short (the full name on hover).
  const chips: { id: string | null; label: string; name?: string }[] = [{ id: null, label: 'Project' }]
  for (const l of flow?.lanes ?? []) {
    if (l.kind === 'you') continue
    if (l.kind === 'system') chips.push({ id: l.lane_id, label: l.role === 's3*' ? 'S3*' : (l.role ?? '').toUpperCase() })
    else {
      const code = l.kind === 'unit' ? unitCode(state, l.unit_id) : null
      chips.push(code ? { id: l.lane_id, label: code, name: state.units[l.unit_id!]?.title ?? l.title } : { id: l.lane_id, label: l.title })
    }
  }
  const why = whyOf(state, at)
  const you = flow?.lanes.find((l) => l.kind === 'you')
  if (you) chips.push({ id: you.lane_id, label: 'You' })
  return (
    <div className="absolute inset-0 flex flex-col" data-testid="flow-canvas">
      <div className="flex shrink-0 flex-wrap items-center gap-2 px-3 pt-3">
        <nav aria-label="Unit path" className="flex min-w-0 items-center gap-1 rounded-lg border bg-panel/90 px-1 py-0.5 shadow-xs backdrop-blur">
          {crumbs}
          {title}
        </nav>
        <ModeSwitch projectId={projectId} />
        <div className="ml-auto flex items-center gap-2">
          {flow && <MeterChip flow={flow} projectId={projectId} onRaised={onRefresh} />}
          <button
            type="button"
            onClick={onPanel}
            className="flex h-8 items-center gap-1.5 rounded-lg border bg-panel/90 px-2.5 text-[12px] text-muted-foreground shadow-xs backdrop-blur hover:text-foreground max-lg:hidden"
            aria-pressed={panelOpen}
            title={panelOpen ? 'Hide the side panel: more room for lanes' : 'Show the side panel (activity, chat)'}
            data-testid="flow-panel-toggle"
          >
            {panelOpen ? <PanelRightClose className="size-3.5" /> : <PanelRightOpen className="size-3.5" />}
            Panel
          </button>
        </div>
      </div>
      {why && <FitLine why={why} compact className="shrink-0 px-4 pt-2.5" />}
      <div className="flex shrink-0 flex-wrap items-center gap-1 px-3 pt-2.5 pb-1">
        {chips.map((c) => (
          <button
            key={c.id ?? 'project'}
            type="button"
            onClick={() => setObserverUi(projectId, { lane: c.id })}
            className={cn(
              'flex max-w-[200px] items-center gap-1 rounded-full border px-2.5 py-0.5 text-[12px] transition-colors',
              ui.lane === c.id ? 'border-foreground bg-foreground text-background' : 'bg-card text-muted-foreground hover:border-foreground/30 hover:text-foreground',
            )}
            data-testid="lane-chip"
            aria-pressed={ui.lane === c.id}
            title={c.name ? `${c.label} ${c.name}` : undefined}
          >
            <span className={cn('shrink-0', c.name && 'font-medium')}>{c.label}</span>
            {c.name && <span className="min-w-0 truncate">{c.name}</span>}
          </button>
        ))}
        <label className={cn('ml-auto flex items-center gap-1.5 text-[12px] text-muted-foreground', ui.lane !== null && 'opacity-50')} title={ui.lane !== null ? 'One lane shows all its steps' : undefined}>
          <span>Show all steps</span>
          <button
            type="button"
            role="switch"
            aria-checked={ui.showAll || ui.lane !== null}
            disabled={ui.lane !== null}
            onClick={() => setObserverUi(projectId, { showAll: !ui.showAll })}
            className={cn('relative h-4 w-7 rounded-full transition-colors', ui.showAll || ui.lane !== null ? 'bg-foreground' : 'bg-foreground/20')}
            data-testid="show-all"
          >
            <span className={cn('absolute top-0.5 size-3 rounded-full bg-background transition-[left]', ui.showAll || ui.lane !== null ? 'left-3.5' : 'left-0.5')} />
          </button>
        </label>
      </div>
      <div className="scrollbar-thin relative min-h-0 flex-1 overflow-auto">
        {flow ? (
          <FlowLanes flow={flow} state={state} events={events} projectId={projectId} onStep={onStep} onDrill={onDrill} />
        ) : error ? (
          <p className="p-10 text-center text-[12.5px] text-muted-foreground">Flow isn't available: {error}</p>
        ) : (
          <p className="flex items-center justify-center gap-2 p-10 text-[12.5px] text-muted-foreground">
            <Loader2 className="size-3.5 animate-spin" /> Building the flow…
          </p>
        )}
      </div>
    </div>
  )
}
