import { useMemo } from 'react'
import { Panel } from '@xyflow/react'
import type { SutraState } from '@/model/state'
import { ancestry } from '@/model/vsm'
import { STATE_COLOR } from '@/components/graph/colors'

const FIT_W = 188
const ROW = 22

type Rect = { x: number; y: number; w: number; h: number }

/**
 * A tidy tree: leaves side by side in creation order, each parent centred over its children,
 * one row per depth. Small trees get roomy slots; big ones get at least 7px per leaf.
 */
export function miniLayout(s: SutraState): { rects: Record<string, Rect>; w: number; h: number } | null {
  const root = s.project.rootUnitId
  if (!root || !s.units[root]) return null
  const leaves = (id: string): number => {
    const kids = s.units[id].children.filter((c) => s.units[c])
    return kids.length ? kids.reduce((n, c) => n + leaves(c), 0) : 1
  }
  const total = leaves(root)
  const slot = Math.max(7, Math.min(34, FIT_W / total))
  const nodeW = Math.min(26, slot - 2.5)
  const nodeH = Math.min(11, Math.max(5, nodeW * 0.55))
  const rects: Record<string, Rect> = {}
  let next = 0
  let depth = 0
  const place = (id: string, d: number): number => {
    depth = Math.max(depth, d)
    const kids = s.units[id].children.filter((c) => s.units[c])
    const cx = kids.length ? (() => {
      const xs = kids.map((c) => place(c, d + 1))
      return (xs[0] + xs[xs.length - 1]) / 2
    })() : (next++ + 0.5) * slot
    rects[id] = { x: cx - nodeW / 2, y: d * ROW, w: nodeW, h: nodeH }
    return cx
  }
  place(root, 0)
  return { rects, w: total * slot, h: depth * ROW + nodeH }
}

/**
 * The whole organisation in the corner (decision 9), with the open unit and its path from the
 * root highlighted. Click a unit to open its diagram.
 */
export function MiniMap({ state, at, onAt, highlight }: { state: SutraState; at: string; onAt: (id: string) => void; highlight?: ReadonlySet<string> }) {
  const shape = state.unitOrder.length
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const box = useMemo(() => miniLayout(state), [shape, state.project.rootUnitId])
  const path = useMemo(() => new Set(ancestry(state, at)), [state, at])
  if (!box || state.unitOrder.length < 2) return null
  const ids = state.unitOrder.filter((id) => state.units[id] && box.rects[id])
  const r = (id: string) => box.rects[id]

  return (
    <Panel position="top-right" className="!m-3 max-sm:!hidden">
      <nav aria-label="Organisation map" className="rounded-xl border bg-panel/90 p-2 shadow-xs backdrop-blur" data-testid="minimap">
        <svg width={box.w} height={box.h} className="block overflow-visible">
          {ids.map((id) => {
            const p = state.units[id].parentId
            if (!p || !box.rects[p]) return null
            const a = r(p)
            const b = r(id)
            const on = path.has(id)
            return (
              <path
                key={`e-${id}`}
                d={`M ${a.x + a.w / 2} ${a.y + a.h} V ${(a.y + a.h + b.y) / 2} H ${b.x + b.w / 2} V ${b.y}`}
                fill="none"
                stroke={on ? 'var(--foreground)' : 'var(--edge)'}
                strokeOpacity={on ? 0.55 : 1}
                strokeWidth={1}
              />
            )
          })}
          {ids.map((id) => {
            const u = state.units[id]
            const b = r(id)
            const current = id === at
            const color = u.failed || highlight?.has(id) ? 'var(--state-failed)' : STATE_COLOR[u.state]
            const busy = Object.keys(u.activeCalls).length > 0
            return (
              <g key={id} className="cursor-pointer" onClick={() => onAt(id)} data-testid={`minimap-unit-${id}`} data-current={current || undefined} role="button" aria-label={`Open ${u.title}`}>
                <title>{u.title}</title>
                {/* A bigger hit area than the dot. */}
                <rect x={b.x - 3} y={b.y - 3} width={b.w + 6} height={b.h + 6} fill="transparent" />
                <rect
                  x={b.x}
                  y={b.y}
                  width={b.w}
                  height={b.h}
                  rx={Math.min(3, b.h / 2.5)}
                  fill={current ? color : `color-mix(in oklch, ${color} ${busy ? 55 : 28}%, var(--panel))`}
                  stroke={current ? 'var(--foreground)' : path.has(id) ? color : 'none'}
                  strokeWidth={current ? 1.5 : 1}
                />
              </g>
            )
          })}
        </svg>
      </nav>
    </Panel>
  )
}
