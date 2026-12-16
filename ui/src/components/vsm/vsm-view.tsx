import { createContext, memo, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  Background,
  BackgroundVariant,
  Panel,
  ReactFlow,
  ReactFlowProvider,
  getViewportForBounds,
  useReactFlow,
  useViewport,
  type Node,
  type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/base.css'
import { Maximize, Minus, Plus } from 'lucide-react'
import type { Role } from '@/contracts/types'
import type { SutraEvent } from '@/model/events'
import type { SutraState } from '@/model/state'
import { useStore } from '@/store/store'
import { cn } from '@/lib/utils'
import { VsmContext, type VsmContextValue } from './context'
import { diagramPulses } from '@/model/vsm'
import { EffectBus, EffectsContext } from './effects'
import { EdgeCard, type EdgeHover } from './edge-card'
import { layoutDiagram, type Diagram, type DiagramEdge } from './layout'
import { nodeTypes as roleNodeTypes } from './nodes'
import { PulsesNode } from './pulses'

export interface VsmViewProps {
  state: SutraState
  /** All events received so far; the view shows `state.count` of them. */
  events: readonly SutraEvent[]
  /** The unit whose diagram fills the canvas. */
  at: string
  selectedRole?: Role | null
  onRole?: (role: Role) => void
  onChild?: (unitId: string) => void
  onYou?: () => void
  /** Units to highlight (the failure view). */
  highlight?: string[]
  /** Following the live head (not scrubbing). */
  live?: boolean
  /** Wall-clock time the last event arrived, to advance the event clock while live. */
  receivedAt?: number | null
  /** Read-only, no chrome (the intake preview). */
  preview?: boolean
  /** Extra chrome over the canvas (breadcrumbs, mini-map, overlay). */
  children?: ReactNode
  className?: string
}

export function VsmView(props: VsmViewProps) {
  return (
    <ReactFlowProvider>
      <View {...props} />
    </ReactFlowProvider>
  )
}

type EdgesNodeT = Node<{ w: number; h: number; edges: DiagramEdge[]; preview: boolean }, 'edges'>

/** Hovering an edge (its id and the pointer in client coordinates), or leaving it. */
const EdgeHoverContext = createContext<(h: EdgeHover | null) => void>(() => {})

/** Every static edge of the diagram in one SVG under the nodes, each with a wide invisible hover target. */
const EdgesNode = memo(function EdgesNode({ data }: NodeProps<EdgesNodeT>) {
  const onHover = useContext(EdgeHoverContext)
  const [hovered, setHovered] = useState<string | null>(null)
  return (
    <svg width={data.w} height={data.h} className="pointer-events-none overflow-visible" data-testid="vsm-edges">
      {data.edges.map((e) => (
        <path
          key={e.id}
          d={e.d}
          data-edge={e.id}
          fill="none"
          strokeLinecap="round"
          strokeLinejoin="round"
          stroke={e.style === 'alarm' ? 'var(--state-failed)' : e.style === 'iface' ? 'var(--state-accepted)' : 'var(--edge)'}
          strokeOpacity={e.style === 'alarm' ? (hovered === e.id ? 0.7 : 0.32) : e.style === 'faint' ? 0.5 : e.style === 'iface' ? 0.6 : 1}
          strokeWidth={(e.style === 'alarm' ? 1.5 : 1.25) + (hovered === e.id ? 1 : 0)}
          strokeDasharray={e.style === 'dashed' ? '3 4' : e.style === 'alarm' ? '2 5' : e.style === 'iface' ? '5 4' : undefined}
        />
      ))}
      {data.preview
        ? null
        : data.edges.map((e) => (
            <path
              key={`hit-${e.id}`}
              d={e.d}
              data-hit={e.id}
              fill="none"
              stroke="transparent"
              strokeWidth={14}
              strokeLinecap="round"
              style={{ pointerEvents: 'stroke' }}
              onMouseEnter={(ev) => {
                setHovered(e.id)
                onHover({ edge: e.id, x: ev.clientX, y: ev.clientY })
              }}
              onMouseMove={(ev) => onHover({ edge: e.id, x: ev.clientX, y: ev.clientY })}
              onMouseLeave={() => {
                setHovered((h) => (h === e.id ? null : h))
                onHover(null)
              }}
            />
          ))}
    </svg>
  )
})

const nodeTypes = { ...roleNodeTypes, edges: EdgesNode, pulses: PulsesNode }

const noop = () => {}
/** More new events than this at once is a jump, not a change to animate. */
const MAX_STEP = 12
/** Replay steps closer together than this are fast scrubbing. */
const FAST_SCRUB_MS = 250

function View({ state, events, at, selectedRole = null, onRole = noop, onChild = noop, onYou = noop, highlight, live = false, receivedAt = null, preview = false, children, className }: VsmViewProps) {
  const bus = useMemo(() => new EffectBus(), [])
  const container = useRef<HTMLDivElement>(null)
  const steps = useStore((s) => s.steps)

  // ---------------------------------------------------------------- layout
  const shapeKey = `${at}|${state.units[at]?.children.join(',') ?? ''}|${Object.keys(state.interfaces).length}`
  const stateRef = useRef(state)
  stateRef.current = state
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const diagram: Diagram = useMemo(() => layoutDiagram(stateRef.current, at), [shapeKey])

  const nodes: Node[] = useMemo(() => {
    const out: Node[] = [
      { id: '__edges', type: 'edges', position: { x: 0, y: 0 }, data: { w: diagram.width, h: diagram.height, edges: diagram.edges, preview }, zIndex: -1, draggable: false, selectable: false, focusable: false },
      { id: '__pulses', type: 'pulses', position: { x: 0, y: 0 }, data: { w: diagram.width, h: diagram.height, edges: diagram.edges, at }, zIndex: 1000, draggable: false, selectable: false, focusable: false },
    ]
    for (const n of diagram.nodes) {
      // React Flow makes non-selectable, non-draggable nodes ignore the pointer; these are buttons.
      const clickable = n.kind === 'role' || n.kind === 'band' || n.kind === 'child' || n.kind === 'you'
      const base = {
        id: n.id,
        position: { x: n.x, y: n.y },
        draggable: false,
        selectable: false,
        focusable: false,
        width: n.w,
        height: n.h,
        style: clickable ? { pointerEvents: 'all' as const } : undefined,
      }
      if (n.kind === 'role') out.push({ ...base, type: 'role', data: { w: n.w, h: n.h, role: n.role } })
      else if (n.kind === 'band') out.push({ ...base, type: 'band', data: { w: n.w, h: n.h } })
      else if (n.kind === 'frame') out.push({ ...base, type: 'frame', data: { w: n.w, h: n.h, count: n.count }, zIndex: -2 })
      else if (n.kind === 'child') out.push({ ...base, type: 'child', data: { w: n.w, h: n.h, unitId: n.unitId } })
      else out.push({ ...base, type: n.kind, data: { w: n.w, h: n.h } })
    }
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [diagram, preview])

  // ---------------------------------------------------------------- the event clock
  const working = Object.values(state.units).some((u) => Object.keys(u.activeCalls).length > 0)
  const [tick, setTick] = useState(0)
  useEffect(() => {
    if (!live || !working) return
    const t = setInterval(() => setTick((x) => x + 1), 1000)
    return () => clearInterval(t)
  }, [live, working])
  const lastTs = state.lastTs ? Date.parse(state.lastTs) : 0
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const now = useMemo(() => lastTs + (live && receivedAt ? Math.max(0, Date.now() - receivedAt) : 0), [lastTs, live, receivedAt, tick])

  const highlightSet = useMemo(() => new Set(highlight ?? []), [highlight])
  const ctx: VsmContextValue = {
    state,
    at,
    now,
    live,
    preview,
    selectedRole,
    highlight: highlightSet,
    lastStep: (id) => steps[id]?.at(-1) ?? null,
    onRole,
    onChild,
    onYou,
  }
  // ---------------------------------------------------------------- pulses (decisions 15, 20)
  // Motion only on change: a few new events while following live or stepping through a replay.
  // A big jump (scrubbing, opening a project) and fast scrubbing animate nothing.
  const seen = useRef({ count: state.count, at })
  const lastAnimated = useRef(-Infinity)
  useEffect(() => {
    const was = seen.current
    seen.current = { count: state.count, at }
    if (preview || was.at !== at) return
    const delta = state.count - was.count
    if (delta <= 0 || delta > MAX_STEP) return
    if (!live) {
      const t = performance.now()
      if (t - lastAnimated.current < FAST_SCRUB_MS) return
      lastAnimated.current = t
    }
    const timers: ReturnType<typeof setTimeout>[] = []
    for (const e of events.slice(was.count, state.count))
      for (const p of diagramPulses(e, state, at)) {
        if (p.edge) bus.pulse(p)
        else if (p.flash) {
          const f = { key: p.key, node: p.flash, tone: p.tone }
          if (p.delay) timers.push(setTimeout(() => bus.flash(f), p.delay))
          else bus.flash(f)
        }
      }
    return () => timers.forEach(clearTimeout)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.count, at])

  // ---------------------------------------------------------------- edge hover card
  const [hover, setHover] = useState<EdgeHover | null>(null)

  return (
    <EffectsContext.Provider value={bus}>
      <EdgeHoverContext.Provider value={setHover}>
      <VsmContext.Provider value={ctx}>
        <div ref={container} className={cn('sutra-graph relative h-full w-full', className)} data-testid="vsm-view" data-at={at} data-count={state.count}>
          <ReactFlow
            nodes={nodes}
            edges={[]}
            nodeTypes={nodeTypes}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable={false}
            panOnScroll={!preview}
            panOnDrag={!preview}
            zoomOnScroll={false}
            zoomOnPinch={!preview}
            zoomOnDoubleClick={false}
            minZoom={0.2}
            maxZoom={2}
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={22} size={1.1} color="var(--dots)" />
            <AutoFit diagram={diagram} shape={shapeKey} container={container} preview={preview} />
            {!preview && <ZoomControls diagram={diagram} container={container} preview={preview} />}
            {children}
          </ReactFlow>
          {hover && <EdgeCard hover={hover} state={state} events={events} at={at} container={container} />}
        </div>
      </VsmContext.Provider>
      </EdgeHoverContext.Provider>
    </EffectsContext.Provider>
  )
}

/** Frame the diagram, never zooming in past 100%. Leaves room for the chrome above and the scrubber below. */
function fit(rf: ReturnType<typeof useReactFlow>, d: Diagram, el: HTMLElement | null, duration: number, preview: boolean) {
  if (!el) return
  const { width, height } = el.getBoundingClientRect()
  if (!width || !height) return
  const pad = preview
    ? ({ top: '16px', right: '16px', bottom: '16px', left: '16px' } as const)
    : ({ top: '64px', right: '24px', bottom: '112px', left: '24px' } as const)
  const vp = getViewportForBounds({ x: 0, y: 0, width: d.width, height: d.height }, width, height, 0.2, 1, pad)
  void rf.setViewport(vp, { duration })
}

function AutoFit({ diagram, shape, container, preview }: { diagram: Diagram; shape: string; container: React.RefObject<HTMLDivElement | null>; preview: boolean }) {
  const rf = useReactFlow()
  const first = useRef(true)
  useEffect(() => {
    const t = setTimeout(() => {
      fit(rf, diagram, container.current, first.current ? 0 : 450, preview)
      first.current = false
    }, 0)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shape])
  // Re-frame when the canvas is resized (the panel opens, the window narrows).
  useEffect(() => {
    const el = container.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let t: ReturnType<typeof setTimeout> | null = null
    const ro = new ResizeObserver(() => {
      if (t) clearTimeout(t)
      t = setTimeout(() => fit(rf, diagram, el, 0, preview), 80)
    })
    ro.observe(el)
    return () => {
      ro.disconnect()
      if (t) clearTimeout(t)
    }
  }, [rf, diagram, container, preview])
  return null
}

function ZoomControls({ diagram, container, preview }: { diagram: Diagram; container: React.RefObject<HTMLDivElement | null>; preview: boolean }) {
  const rf = useReactFlow()
  const { zoom } = useViewport()
  const btn = 'flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground'
  return (
    <Panel position="bottom-left" className="!m-3 !mb-[68px] max-sm:!hidden">
      <div className="flex items-center gap-0.5 rounded-lg border bg-panel/90 p-0.5 shadow-xs backdrop-blur">
        <button type="button" className={btn} onClick={() => void rf.zoomOut({ duration: 200 })} aria-label="Zoom out">
          <Minus className="size-3.5" />
        </button>
        <span className="tabular w-10 text-center text-[11px] text-muted-foreground">{Math.round(zoom * 100)}%</span>
        <button type="button" className={btn} onClick={() => void rf.zoomIn({ duration: 200 })} aria-label="Zoom in">
          <Plus className="size-3.5" />
        </button>
        <div className="mx-0.5 h-4 w-px bg-border" />
        <button type="button" className={btn} onClick={() => fit(rf, diagram, container.current, 400, preview)} aria-label="Fit to view">
          <Maximize className="size-3.5" />
        </button>
      </div>
    </Panel>
  )
}
