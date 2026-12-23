import { Fragment, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ChevronRight, CornerDownRight, GitFork, Sparkles, User } from 'lucide-react'
import type { SutraEvent } from '@/model/events'
import type { SutraState } from '@/model/state'
import { describe } from '@/model/labels'
import { setObserverUi, useObserverUi } from '@/model/observer-ui'
import { clock, money } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { FlowData, FlowLane, FlowStep } from '@/source/types'
import { unitCode, unitLabel } from '@/model/unit-code'
import { TONE_DOT } from '@/components/project/timeline'
import { fixText } from '@/lib/mini-md'
import { partCalls, splitOf } from '@/model/role-split'
import { SplitParts } from './split-parts'

/**
 * Flow (docs/observer.md 2–8): swim lanes for You, S5…S2 and each child unit (or Work), time running
 * down. Project shows every lane's key steps; a lane chip shows one lane alone with all its steps.
 * Trouble is always shown and coloured; links the log proves join steps across lanes.
 */
export function FlowLanes({
  flow,
  state,
  events,
  projectId,
  onStep,
  onDrill,
}: {
  flow: FlowData
  state: SutraState
  events: readonly SutraEvent[]
  projectId: string
  onStep: (s: FlowStep) => void
  onDrill: (unitId: string) => void
}) {
  const ui = useObserverUi(projectId)
  const lanes = ui.lane ? flow.lanes.filter((l) => l.lane_id === ui.lane) : flow.lanes
  const laneIds = new Set(lanes.map((l) => l.lane_id))
  const all = ui.showAll || ui.lane !== null
  const parts = useMemo(() => partCalls(events), [events, events.length])
  const steps = useMemo(
    () =>
      flow.steps
        .filter((s) => laneIds.has(s.lane_id) && !(s.call_id && parts.has(s.call_id)) && (all || s.importance === 'key' || s.trouble || s.is_split || ui.glow.includes(s.step_id) || ui.selected === s.step_id))
        .sort((a, b) => a.seq_from - b.seq_from),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [flow, ui.lane, all, ui.glow, ui.selected, parts],
  )
  const col = (laneId: string) => lanes.findIndex((l) => l.lane_id === laneId)
  const single = lanes.length === 1
  // A lane with nothing in view stays, but narrow, so the busy lanes fit on screen.
  const busy = new Set(steps.map((s) => s.lane_id))
  // Lanes share the width (the whole run at a glance); the canvas scrolls sideways only when even the
  // minimums don't fit.
  const width = (l: FlowLane) => (single ? 'minmax(360px, 560px)' : busy.has(l.lane_id) ? 'minmax(120px, 1fr)' : 'minmax(72px, 0.4fr)')
  const grid = { gridTemplateColumns: `44px ${lanes.map(width).join(' ')}` }
  // Until the observer writes a lane's line, a plain one from the steps: "7 calls; last: S5 · identity".
  const fallback = useMemo(() => {
    const m = new Map<string, string>()
    for (const l of flow.lanes) {
      const mine = flow.steps.filter((x) => x.lane_id === l.lane_id)
      const calls = mine.filter((x) => x.kind === 'call')
      const last = (calls.length ? calls : mine).at(-1)
      if (!last) continue
      const head = calls.length ? plural(calls.length, 'call') : plural(mine.length, 'step')
      m.set(l.lane_id, `${head}; last: ${last.caption ?? last.title}`)
    }
    return m
  }, [flow])

  // Connectors: measured from the rendered boxes, redrawn when the layout changes.
  const box = useRef<HTMLDivElement>(null)
  const [paths, setPaths] = useState<{ d: string; kind: string; key: string }[]>([])
  const [open, setOpen] = useState<Set<string>>(new Set())
  useLayoutEffect(() => {
    const root = box.current
    if (!root) return
    const draw = () => {
      const base = root.getBoundingClientRect()
      const rect = (id: string) => root.querySelector<HTMLElement>(`[data-step="${CSS.escape(id)}"]`)?.getBoundingClientRect()
      const out: { d: string; kind: string; key: string }[] = []
      for (const l of flow.links) {
        const a = rect(l.from_step)
        const b = rect(l.to_step)
        if (!a || !b) continue
        const sameCol = Math.abs(a.left - b.left) < 4
        const ax = sameCol ? a.left - base.left + 10 : a.left < b.left ? a.right - base.left : a.left - base.left
        const ay = a.top - base.top + (sameCol ? a.height : a.height / 2)
        const bx = sameCol ? b.left - base.left + 10 : a.left < b.left ? b.left - base.left : b.right - base.left
        const by = b.top - base.top + (sameCol ? 0 : b.height / 2)
        const dx = (bx - ax) / 2
        const d = sameCol ? `M${ax},${ay} C${ax - 18},${ay + 12} ${bx - 18},${by - 12} ${bx},${by}` : `M${ax},${ay} C${ax + dx},${ay} ${bx - dx},${by} ${bx},${by}`
        out.push({ d, kind: l.kind, key: `${l.from_step}>${l.to_step}` })
      }
      setPaths(out)
    }
    draw()
    const ro = new ResizeObserver(draw)
    ro.observe(root)
    return () => ro.disconnect()
  }, [flow, steps, lanes.length, open])

  const toggle = (id: string) => setOpen((o) => {
    const n = new Set(o)
    if (n.has(id)) n.delete(id)
    else n.add(id)
    return n
  })

  return (
    <div className="min-w-fit px-3 pb-48" data-testid="flow-lanes">
      {/* Lane headers with their contribution cards: they stay in view while the steps scroll. */}
      <div className="sticky top-0 z-10 grid gap-x-2 bg-background/92 pt-2 pb-2 backdrop-blur" style={grid}>
        <div />
        {lanes.map((l) => (
          <LaneHead key={l.lane_id} lane={l} state={state} onDrill={onDrill} quiet={!single && !busy.has(l.lane_id)} fallback={fallback.get(l.lane_id) ?? null} />
        ))}
      </div>
      <div ref={box} className="relative grid gap-x-2 gap-y-1.5" style={grid}>
        <svg className="pointer-events-none absolute inset-0 h-full w-full overflow-visible" aria-hidden>
          <defs>
            <marker id="flow-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
              <path d="M0,0 L8,4 L0,8 z" className="fill-foreground/35" />
            </marker>
          </defs>
          {paths.map((p) => (
            <path
              key={p.key}
              d={p.d}
              fill="none"
              markerEnd="url(#flow-arrow)"
              strokeWidth={1.25}
              strokeDasharray={p.kind === 'interface' || p.kind === 'contract' ? '4 3' : undefined}
              className={cn(p.kind === 'rework' ? 'stroke-blocked/70' : 'stroke-foreground/30')}
            />
          ))}
        </svg>
        {/* Faint lane guides. */}
        {lanes.map((l, i) => (
          <div key={l.lane_id} className="pointer-events-none border-x border-dashed border-border/50" style={{ gridColumn: i + 2, gridRow: `1 / span ${Math.max(1, steps.length)}` }} />
        ))}
        {steps.map((s, r) => (
          <Fragment key={s.step_id}>
            <div className="tabular self-start pt-2 text-right text-[10px] whitespace-nowrap text-faint" style={{ gridColumn: 1, gridRow: r + 1 }}>
              {short(s.ts_start)}
            </div>
            <div style={{ gridColumn: col(s.lane_id) + 2, gridRow: r + 1 }} className="relative z-[1] min-w-0">
              <StepBox
                step={s}
                lane={lanes[col(s.lane_id)]}
                selected={ui.selected === s.step_id}
                glow={ui.glow.includes(s.step_id)}
                expanded={open.has(s.step_id)}
                onToggle={() => toggle(s.step_id)}
                onClick={() => onStep(s)}
                onPart={(id) => {
                  const part = flow.steps.find((x) => x.call_id === id)
                  if (part) onStep(part)
                }}
                state={state}
                events={events}
              />
            </div>
          </Fragment>
        ))}
        {steps.length === 0 && (
          <p className="py-10 text-center text-[12.5px] text-muted-foreground" style={{ gridColumn: `1 / span ${lanes.length + 1}` }}>
            {ui.lane ? 'This lane has no steps yet.' : 'No key steps yet. Turn on "Show all steps" to see every step.'}
          </p>
        )}
      </div>
    </div>
  )
}

const STAT_LABEL: Record<string, string> = {
  files: 'file',
  files_delivered: 'file',
  turns: 'turn',
  calls: 'call',
  audits_passed: 'audit passed',
  audits_failed: 'audit failed',
  rework: 'rework',
  decisions: 'decision',
  messages: 'message',
  approvals: 'approval',
  split: 'split',
}

/** "1 call", "7 calls"; "2 audits passed". */
function plural(n: number, one: string): string {
  if (n === 1 || one === 'rework') return `${n} ${one}`
  const [w, ...rest] = one.split(' ')
  return [`${n} ${w}s`, ...rest].join(' ')
}

/** The card's stats as short parts: money first, zeros dropped, the unit's state left to the canvas. */
function stats(lane: FlowLane): string[] {
  const all = Object.entries(lane.card.stats ?? {}).filter(([k, v]) => k !== 'state' && v !== 0 && v !== '' && v !== null)
  const cost = all.filter(([k]) => k === 'cost' || k === 'cost_usd').map(([, v]) => money(Number(v)))
  return [...cost, ...all.filter(([k]) => k !== 'cost' && k !== 'cost_usd').map(([k, v]) => (typeof v === 'number' ? plural(v, STAT_LABEL[k] ?? k.replace(/_/g, ' ')) : `${v} ${k.replace(/_/g, ' ')}`))]
}

function LaneHead({ lane, state, onDrill, quiet, fallback }: { lane: FlowLane; state: SutraState; onDrill: (id: string) => void; quiet?: boolean; fallback: string | null }) {
  const unit = lane.kind === 'unit' && lane.unit_id ? state.units[lane.unit_id] : null
  const code = lane.kind === 'system' ? (lane.role === 's3*' ? 'S3*' : lane.role?.toUpperCase()) : null
  // A unit lane leads with its VSM code (S1.2), its name small and grey after it, like "S3" beside S3.
  const uc = unit ? unitCode(state, unit.id) : null
  const line = lane.card.line ? fixText(lane.card.line) : fallback
  const st = stats(lane)
  return (
    <div className="min-w-0 rounded-lg border bg-card px-2.5 py-2 shadow-xs" data-testid="flow-lane" data-lane={lane.lane_id}>
      <div className="flex items-baseline gap-1.5">
        {lane.kind === 'you' && <User className="size-3 shrink-0 self-center text-muted-foreground" />}
        {unit ? (
          <button
            type="button"
            className="flex min-w-0 items-baseline gap-1.5 text-left hover:underline"
            onClick={() => onDrill(unit.id)}
            title={`Open ${uc ? `${uc} ` : ''}${unit.title}'s flow`}
          >
            {uc ? (
              <>
                <span className="shrink-0 text-[12.5px] font-semibold">{uc}</span>
                <span className="min-w-0 truncate text-[10.5px] text-faint">{unit.title}</span>
              </>
            ) : (
              <span className="min-w-0 truncate text-[12.5px] font-semibold">{lane.title}</span>
            )}
          </button>
        ) : (
          <span className="min-w-0 truncate text-[12.5px] font-semibold">{lane.title}</span>
        )}
        {code && <span className="font-mono text-[10.5px] text-faint">{code}</span>}
        {!quiet && unit && unit.children.length > 0 && <span className="ml-auto shrink-0 text-[10.5px] text-faint">{unit.children.length} inside</span>}
      </div>
      {quiet ? (
        <p className="mt-1 text-[11px] leading-snug text-faint">{st.length ? 'Nothing shown' : 'Nothing yet'}</p>
      ) : line ? (
        <p className="mt-1 line-clamp-3 text-[11.5px] leading-snug text-muted-foreground" title={line} data-testid="lane-card-line">
          {line}
        </p>
      ) : st.length ? null : (
        <p className="mt-1 text-[11.5px] leading-snug text-faint">{lane.kind === 'you' ? 'Your messages and decisions' : 'Nothing yet in this run'}</p>
      )}
      {!quiet && st.length > 0 && <div className="tabular mt-1 truncate text-[10.5px] text-faint">{st.join(' · ')}</div>}
    </div>
  )
}

function StepBox({
  step,
  lane,
  selected,
  glow,
  expanded,
  onToggle,
  onClick,
  onPart,
  state,
  events,
}: {
  step: FlowStep
  lane: FlowLane | undefined
  selected: boolean
  glow: boolean
  expanded: boolean
  onToggle: () => void
  onClick: () => void
  onPart: (callId: string) => void
  state: SutraState
  events: readonly SutraEvent[]
}) {
  // In a unit's lane the step's title leads with the unit's code ("S1.2 · start work"), as S5's do ("S5 · intake").
  const laneCode = lane?.kind === 'unit' ? unitCode(state, lane.unit_id) : null
  const title = laneCode ? `${laneCode} · ${step.title.replace(/^(Work|Workers|Worker|S1) · /, '')}` : step.title
  const text = fixText(step.caption ?? title)
  const split = useMemo(() => splitOf(events, step.call_id), [events, events.length, step.call_id])
  const sub = step.caption ? title : null
  const inner = useMemo(() => {
    if (!expanded) return []
    const set = new Set(step.event_seqs)
    return events.filter((e) => set.has(e.seq)).map((e) => ({ e, d: describe(e, state) }))
  }, [expanded, step.event_seqs, events, state])
  const unit = step.unit_id && lane?.kind === 'unit' && step.unit_id !== lane.unit_id ? unitLabel(state, step.unit_id) : null
  return (
    <div
      className={cn(
        'group relative overflow-hidden rounded-lg border bg-card text-left shadow-xs transition-[box-shadow,border-color]',
        step.trouble === 'red' && 'border-failed/45',
        step.trouble === 'amber' && 'border-blocked/45',
        step.is_split && 'border-working/50 bg-[color-mix(in_oklab,var(--card),var(--state-working)_6%)]',
        selected && 'ring-2 ring-foreground/35',
        glow && 'flow-glow',
      )}
      data-step={step.step_id}
      data-testid="flow-step"
      data-trouble={step.trouble ?? undefined}
      data-selected={selected || undefined}
      data-glow={glow || undefined}
    >
      {step.trouble && <span className={cn('absolute inset-y-0 left-0 w-[3px]', step.trouble === 'red' ? 'bg-failed' : 'bg-blocked')} aria-hidden />}
      <div className="flex items-start gap-1">
        <button type="button" onClick={onClick} className="min-w-0 flex-1 px-2.5 py-1.5 text-left" title={step.caption ? `${step.caption}\n${title}` : title}>
          {/* The text gets the full width (up to 3 lines; all of it on hover and in the panel); tags go below. */}
          <span className={cn('line-clamp-3 text-[12px] leading-snug', step.trouble === 'red' && 'text-failed', step.kind === 'code' && !step.trouble && 'text-muted-foreground')}>{text}</span>
          {(sub || unit || step.is_split) && (
            <span className="mt-0.5 flex min-w-0 items-center gap-1 text-[10.5px] text-faint">
              {step.is_split && (
                <span className="flex shrink-0 items-center gap-0.5 rounded bg-working/12 px-1 text-[10px] font-medium text-working">
                  <GitFork className="size-2.5" /> Split
                </span>
              )}
              {step.kind === 'call' && !step.caption && <Sparkles className="size-2.5 shrink-0" aria-label="Not captioned yet" />}
              <span className="min-w-0 truncate">
                {unit && <>{unit} · </>}
                {sub}
              </span>
            </span>
          )}
        </button>
        {step.event_seqs.length > 1 && (
          <button
            type="button"
            onClick={onToggle}
            className="mt-1 mr-1 flex shrink-0 items-center gap-0.5 rounded px-1 py-0.5 text-[10px] text-faint hover:bg-accent hover:text-foreground"
            aria-expanded={expanded}
            aria-label={expanded ? 'Hide the events inside' : 'Show the events inside'}
          >
            {step.event_seqs.length}
            <ChevronRight className={cn('size-3 transition-transform', expanded && 'rotate-90')} />
          </button>
        )}
      </div>
      {split && <SplitParts split={split} onPart={onPart} />}
      {expanded && (
        <ul className="space-y-0.5 border-t px-2.5 py-1.5" data-testid="flow-step-events">
          {inner
            .filter((x) => !x.d.quiet || inner.length < 6)
            .map(({ e, d }) => (
              <li key={e.seq} className="flex gap-1.5 text-[11px] leading-snug">
                <span className={cn('mt-[5px] size-1.5 shrink-0 rounded-full', TONE_DOT[d.tone])} />
                <span className="min-w-0 break-words text-muted-foreground">{d.text}</span>
                <span className="tabular ml-auto shrink-0 text-[10px] text-faint">#{e.seq}</span>
              </li>
            ))}
        </ul>
      )}
    </div>
  )
}

/** A code step's small event card (docs/observer.md 8): its events, in the right rail. */
export function CodeStepCard({ step, state, events, onClose }: { step: FlowStep; state: SutraState; events: readonly SutraEvent[]; onClose: () => void }) {
  const set = new Set(step.event_seqs)
  const list = events.filter((e) => set.has(e.seq)).map((e) => ({ e, d: describe(e, state) }))
  return (
    <div className="m-4 space-y-2 rounded-xl border bg-card p-3 shadow-xs" data-testid="code-step-card">
      <div className="flex items-start gap-2">
        <CornerDownRight className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
        <div className="min-w-0 flex-1">
          <div className="text-[11px] text-muted-foreground">
            {step.lane_id.startsWith('unit:') ? unitLabel(state, step.lane_id.slice(5)) : step.lane_id === 'you' ? 'You' : step.lane_id.toUpperCase()} · {clock(step.ts_start)}
          </div>
          <div className={cn('text-[13px] font-medium', step.trouble === 'red' && 'text-failed')}>{fixText(step.caption ?? step.title)}</div>
        </div>
        <button type="button" onClick={onClose} className="text-[11px] text-muted-foreground hover:text-foreground">
          Close
        </button>
      </div>
      <ul className="space-y-1">
        {list.map(({ e, d }) => (
          <li key={e.seq} className="flex gap-2 text-[12px] leading-relaxed">
            <span className={cn('mt-[7px] size-1.5 shrink-0 rounded-full', TONE_DOT[d.tone])} />
            <span className="min-w-0">{d.text}</span>
            <span className="tabular ml-auto shrink-0 text-[10.5px] text-faint">#{e.seq}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

export function selectStep(projectId: string, s: FlowStep | null) {
  setObserverUi(projectId, { selected: s?.step_id ?? null, focusCall: s?.kind === 'call' ? (s.call_id ?? null) : null })
}

/** "15:30:04": the gutter's time, one line. */
function short(ts: string | null | undefined): string {
  if (!ts) return ''
  return new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
}
