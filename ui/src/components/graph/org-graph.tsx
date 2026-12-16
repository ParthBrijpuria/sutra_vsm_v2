import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Background,
  BackgroundVariant,
  Panel,
  ReactFlow,
  ReactFlowProvider,
  getViewportForBounds,
  useReactFlow,
  useViewport,
  type Edge,
} from '@xyflow/react'
import '@xyflow/react/dist/base.css'
import { Maximize, Minus, Plus } from 'lucide-react'
import { stallOf } from '@/model/stall'
import type { Role } from '@/contracts/types'
import type { SutraEvent } from '@/model/events'
import type { SutraState, UnitModel } from '@/model/state'
import { cn } from '@/lib/utils'
import { EffectsContext, ZoomTierContext, tierFor, type ZoomTier } from './context'
import { edgeTypes, type InterfaceEdgeType, type TreeEdgeType } from './edges'
import { HUB_DY, NODE_H, NODE_W, layoutTree, structureKey, type Positions } from './layout'
import { EffectBus, effectsFor } from './pulses'
import { budgetLabel, nodeTypes, type UnitNodeData, type UnitNodeType } from './unit-node'
import { useTweenedPositions } from './use-tween'

interface Props {
  state: SutraState
  /** All events received so far; the graph shows `state.count` of them. */
  events: readonly SutraEvent[]
  selectedId: string | null
  onSelect: (unitId: string | null) => void
  /** Units to highlight (the failure view). */
  highlight?: string[]
  className?: string
}

export function OrgGraph(props: Props) {
  return (
    <ReactFlowProvider>
      <Graph {...props} />
    </ReactFlowProvider>
  )
}

const RECENT_WINDOW = 10

function Graph({ state, events, selectedId, onSelect, highlight, className }: Props) {
  const bus = useMemo(() => new EffectBus(), [])
  const container = useRef<HTMLDivElement>(null)
  const [tier, setTier] = useState<ZoomTier>('mid')

  // ---------------------------------------------------------------- layout
  const key = structureKey(state)
  const [target, setTarget] = useState<Positions>({})
  const stateRef = useRef(state)
  stateRef.current = state
  useEffect(() => {
    let cancelled = false
    void layoutTree(stateRef.current).then((p) => {
      if (!cancelled) setTarget(p)
    })
    return () => {
      cancelled = true
    }
  }, [key])

  const spawn = useCallback((id: string, current: Positions) => {
    const parent = stateRef.current.units[id]?.parentId
    if (parent && current[parent]) return { x: current[parent].x, y: current[parent].y + 24 }
    return null
  }, [])
  const positions = useTweenedPositions(target, spawn)

  // ---------------------------------------------------------------- effects (pulses)
  const prevCount = useRef(state.count)
  useEffect(() => {
    const prev = prevCount.current
    prevCount.current = state.count
    const delta = state.count - prev
    if (delta <= 0 || delta > 12) return
    // Let React commit new nodes/edges before pulses look for them.
    const fresh = events.slice(prev, state.count)
    const t = setTimeout(() => {
      for (const e of fresh) for (const fx of effectsFor(e, stateRef.current)) bus.emit(fx)
    }, 30)
    return () => clearTimeout(t)
  }, [state.count, events, bus])

  // ---------------------------------------------------------------- nodes and edges
  const createdRecently = useMemo(() => {
    const out = new Set<string>()
    for (const u of Object.values(state.units)) if (state.lastSeq - u.createdSeq < 40) out.add(u.id)
    return out
  }, [state])

  const pendingByUnit = useMemo(() => {
    const m: Record<string, number> = {}
    for (const id of state.approvalOrder) {
      const a = state.approvals[id]
      if (a.status === 'pending' && a.unitId) m[a.unitId] = (m[a.unitId] ?? 0) + 1
    }
    return m
  }, [state])

  const nodes: UnitNodeType[] = useMemo(() => {
    const out: UnitNodeType[] = []
    for (const id of state.unitOrder) {
      const u = state.units[id]
      const pos = positions[id]
      if (!u || !pos) continue
      out.push({
        id,
        type: 'unit',
        position: pos,
        data: nodeData(state, u, pendingByUnit[id] ?? 0, selectedId === id, createdRecently.has(id), highlight),
        draggable: false,
        selectable: false,
        connectable: false,
        width: NODE_W,
        height: NODE_H,
      })
    }
    return out
  }, [state, positions, pendingByUnit, selectedId, createdRecently, highlight])

  const edges: Edge[] = useMemo(() => {
    const out: Edge[] = []
    for (const id of state.unitOrder) {
      const u = state.units[id]
      if (!u?.parentId || !positions[id] || !positions[u.parentId]) continue
      const leafBusy = Object.values(u.activeCalls).some((c) => c.role === 'leaf')
      out.push({
        id: `t:${id}`,
        type: 'tree',
        source: u.parentId,
        target: id,
        data: { active: leafBusy, muted: u.cancelled, failed: u.failed, created: true },
        selectable: false,
        focusable: false,
      } satisfies TreeEdgeType)
    }
    for (const i of Object.values(state.interfaces)) {
      const { provider, consumers = [] } = i.spec
      if (!positions[provider] || !positions[i.via]) continue
      for (const c of consumers) {
        if (!positions[c]) continue
        out.push({
          id: `i:${i.spec.id}:${c}`,
          type: 'iface',
          source: provider,
          target: c,
          data: {
            parent: i.via,
            published: !!i.published,
            valid: i.published?.valid ?? true,
            name: i.spec.name,
            blocked: !!state.units[c]?.blockedOn,
          },
          selectable: false,
          focusable: false,
          zIndex: 1,
        } satisfies InterfaceEdgeType)
      }
    }
    return out
  }, [state, positions])

  return (
    <EffectsContext.Provider value={bus}>
      <ZoomTierContext.Provider value={tier}>
        <div ref={container} className={cn('sutra-graph relative h-full w-full', className)}>
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            onNodeClick={(_, n) => onSelect(n.id === selectedId ? null : n.id)}
            onPaneClick={() => onSelect(null)}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable={false}
            panOnScroll
            zoomOnPinch
            zoomOnDoubleClick={false}
            minZoom={0.2}
            maxZoom={2}
            proOptions={{ hideAttribution: true }}
            fitView={false}
          >
            <Background variant={BackgroundVariant.Dots} gap={22} size={1.1} color="var(--dots)" />
            <ViewportTracker onTier={setTier} />
            <AutoFit target={target} structure={key} container={container} />
            <ZoomControls target={target} container={container} />
          </ReactFlow>
        </div>
      </ZoomTierContext.Provider>
    </EffectsContext.Provider>
  )
}

function nodeData(
  s: SutraState,
  u: UnitModel,
  pending: number,
  selected: boolean,
  isNew: boolean,
  highlight?: string[],
): UnitNodeData {
  const calls = Object.values(u.activeCalls).sort((a, b) => b.startedSeq - a.startedSeq)
  const active = [...new Set(calls.map((c) => c.role))] as Role[]
  const recent = (Object.entries(u.lastActive) as [Role, number][])
    .filter(([, seq]) => s.lastSeq - seq <= RECENT_WINDOW)
    .map(([r]) => r)
  const total = {
    cost: u.budget.allocated.cost_usd + u.budget.drawnIn.cost_usd,
    turns: u.budget.allocated.turns + u.budget.drawnIn.turns,
    secs: u.budget.allocated.seconds + u.budget.drawnIn.seconds,
  }
  const spent = u.budget.treeSpent
  const used = Math.max(total.cost > 0 ? spent.cost_usd / total.cost : 0, total.turns > 0 ? spent.turns / total.turns : 0)
  const openSignal = s.signals.some(
    (sig) =>
      sig.unitId === u.id &&
      ((sig.approvalId && s.approvals[sig.approvalId]?.status === 'pending') || (!sig.approvalId && s.lastSeq - sig.seq < 6)),
  )
  const lowSignal = s.signals.some(
    (sig) => sig.unitId === u.id && sig.trigger === 'low_budget' && (!sig.approvalId || s.approvals[sig.approvalId]?.status === 'pending'),
  )
  const s2Seq = u.lastActive.s2
  return {
    id: u.id,
    title: u.title,
    goal: u.contract?.goal ?? '',
    state: u.state,
    kind: u.kind,
    isRoot: u.parentId === null,
    childCount: u.children.length,
    checks: u.checks,
    pending,
    active,
    recent,
    purpose: calls[0]?.purpose ?? null,
    callFailed: (() => {
      const st = stallOf(u)
      return st ? `${st.failure.role.toUpperCase()}: ${st.failure.error}` : null
    })(),
    held: u.held?.reason ?? null,
    activeRole: calls[0]?.role ?? null,
    budgetUsed: used,
    budgetLabel: budgetLabel(used, spent.cost_usd, total.cost, spent.turns, total.turns, total.secs),
    low: lowSignal || used > 0.9,
    failed: u.failed || (highlight?.includes(u.id) ?? false),
    blocked: !!u.blockedOn,
    paused: u.paused || s.project.paused,
    cancelled: u.cancelled || s.project.cancelled,
    signal: openSignal,
    selected,
    s2Active: s2Seq !== undefined && s.lastSeq - s2Seq <= 2,
    s2Recent: s2Seq !== undefined && s.lastSeq - s2Seq <= RECENT_WINDOW,
    isNew,
    reworking: u.state === 'working' && u.reworkCount > 0 && !!u.lastStateReason,
  }
}

function boundsOf(p: Positions) {
  const xs = Object.values(p)
  if (!xs.length) return null
  const minX = Math.min(...xs.map((q) => q.x))
  const minY = Math.min(...xs.map((q) => q.y))
  const maxX = Math.max(...xs.map((q) => q.x + NODE_W))
  const maxY = Math.max(...xs.map((q) => q.y + NODE_H + HUB_DY))
  return { x: minX, y: minY, width: maxX - minX, height: maxY - minY }
}

function ViewportTracker({ onTier }: { onTier: (t: ZoomTier) => void }) {
  const { zoom } = useViewport()
  const t = tierFor(zoom)
  useEffect(() => onTier(t), [t, onTier])
  return null
}

/** Frame the whole tree, never zooming in past 100% (a single unit shouldn't fill the screen). */
function fit(rf: ReturnType<typeof useReactFlow>, target: Positions, el: HTMLElement | null, duration: number) {
  const b = boundsOf(target)
  if (!b || !el) return
  const { width, height } = el.getBoundingClientRect()
  if (!width || !height) return
  const vp = getViewportForBounds(b, width, height, 0.2, 1, { top: '72px', right: '56px', bottom: '104px', left: '56px' })
  void rf.setViewport(vp, { duration })
}

/** Re-frame the tree when its shape changes, so a split is always in view. */
function AutoFit({ target, structure, container }: { target: Positions; structure: string; container: React.RefObject<HTMLDivElement | null> }) {
  const rf = useReactFlow()
  const first = useRef(true)
  useEffect(() => {
    if (!Object.keys(target).length) return
    const t = setTimeout(() => {
      fit(rf, target, container.current, first.current ? 0 : 700)
      first.current = false
    }, first.current ? 0 : 60)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, structure])
  return null
}

function ZoomControls({ target, container }: { target: Positions; container: React.RefObject<HTMLDivElement | null> }) {
  const rf = useReactFlow()
  const { zoom } = useViewport()
  const btn =
    'flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground'
  return (
    <Panel position="bottom-left" className="!m-3 !mb-[68px]">
      <div className="flex items-center gap-0.5 rounded-lg border bg-panel/90 p-0.5 shadow-xs backdrop-blur">
        <button type="button" className={btn} onClick={() => void rf.zoomOut({ duration: 200 })} aria-label="Zoom out">
          <Minus className="size-3.5" />
        </button>
        <span className="tabular w-10 text-center text-[11px] text-muted-foreground">{Math.round(zoom * 100)}%</span>
        <button type="button" className={btn} onClick={() => void rf.zoomIn({ duration: 200 })} aria-label="Zoom in">
          <Plus className="size-3.5" />
        </button>
        <div className="mx-0.5 h-4 w-px bg-border" />
        <button
          type="button"
          className={btn}
          onClick={() => fit(rf, target, container.current, 500)}
          aria-label="Fit to view"
        >
          <Maximize className="size-3.5" />
        </button>
      </div>
    </Panel>
  )
}
