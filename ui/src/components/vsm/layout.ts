import type { Role } from '@/contracts/types'
import type { SutraState } from '@/model/state'

/**
 * Beer's diagram for one unit (docs/vsm-view.md, "The unit diagram"), as fixed geometry:
 *
 *            You
 *             │
 *   ╭─ Policy · S5
 *   ├─ Strategist · S4
 *   ╰─ Manager · S3 ──────╮
 *             │        Auditor · S3*      │
 *   [ Coordinator · S2 ...............]   │ alarm line
 *   [ Workers · S1: a node, or circles ]──╯
 *   [ Environment ......................]
 */

export interface Box {
  x: number
  y: number
  w: number
  h: number
}

export type DiagramNode =
  | ({ id: 'you'; kind: 'you' } & Box)
  | ({ id: string; kind: 'role'; role: Exclude<Role, 's2'>; worker?: boolean } & Box)
  | ({ id: 's2'; kind: 'band'; role: 's2' } & Box)
  | ({ id: 'workers'; kind: 'frame'; count: number; viable: number } & Box)
  | ({ id: string; kind: 'child'; unitId: string } & Box)
  | ({ id: 'env'; kind: 'env' } & Box)

export interface DiagramEdge {
  id: string
  d: string
  style: 'solid' | 'dashed' | 'alarm' | 'iface' | 'faint'
}

export interface Diagram {
  width: number
  height: number
  nodes: DiagramNode[]
  edges: DiagramEdge[]
}

export const ROLE_W = 316
export const ROLE_H = 72
const GAP = 10
const PAD = 40
const LANE = 44
export const CHILD_W = 152
export const CHILD_H = 140
export const CIRCLE = 112
const CHILD_GAP = 24
const ROW_GAP = 20
const MAX_PER_ROW = 6
const AUD_W = 256

/** A polyline with rounded corners. */
export function rounded(points: [number, number][], r = 12): string {
  if (points.length < 2) return ''
  let d = `M ${points[0][0]} ${points[0][1]}`
  for (let i = 1; i < points.length - 1; i++) {
    const [px, py] = points[i - 1]
    const [x, y] = points[i]
    const [nx, ny] = points[i + 1]
    const l1 = Math.hypot(x - px, y - py)
    const l2 = Math.hypot(nx - x, ny - y)
    const k = Math.min(r, l1 / 2, l2 / 2)
    if (k < 0.5) {
      d += ` L ${x} ${y}`
      continue
    }
    const ax = x - ((x - px) / l1) * k
    const ay = y - ((y - py) / l1) * k
    const bx = x + ((nx - x) / l2) * k
    const by = y + ((ny - y) / l2) * k
    d += ` L ${ax} ${ay} Q ${x} ${y} ${bx} ${by}`
  }
  const [lx, ly] = points[points.length - 1]
  return `${d} L ${lx} ${ly}`
}

export const WORKER_H = 132

/**
 * A worker's diagram: only the worker, with You above it and its
 * Environment below. No S2–S5: a unit gets those when its own split is approved, at any depth.
 */
function workerDiagram(): Diagram {
  const width = 640
  const you: Box = { x: width / 2 - 84, y: 0, w: 168, h: 48 }
  const worker: Box = { x: width / 2 - ROLE_W / 2 - 40, y: 96, w: ROLE_W + 80, h: WORKER_H }
  const env: Box = { x: PAD, y: worker.y + worker.h + 40, w: width - 2 * PAD, h: 44 }
  return {
    width,
    height: env.y + env.h + 8,
    nodes: [
      { id: 'you', kind: 'you', ...you },
      { id: 'leaf', kind: 'role', role: 'leaf', worker: true, ...worker },
      { id: 'env', kind: 'env', ...env },
    ],
    edges: [{ id: 'you', d: rounded([[width / 2, you.y + you.h], [width / 2, worker.y]]), style: 'solid' }],
  }
}

/** The diagram of unit `at` in state `s`. Children are laid out in balanced rows of at most six. */
export function layoutDiagram(s: SutraState, at: string): Diagram {
  const u = s.units[at]
  if (u && u.kind !== 'viable') return workerDiagram()
  const kids = u?.children.filter((c) => s.units[c]) ?? []
  const n = kids.length
  const rows = n ? Math.ceil(n / MAX_PER_ROW) : 0
  const perRow = n ? Math.ceil(n / rows) : 0
  const rowW = perRow * CHILD_W + Math.max(0, perRow - 1) * CHILD_GAP

  const stackSpan = ROLE_W + 64 + AUD_W // the stack, a gap, the Auditor
  const bandW = Math.max(stackSpan + 120, rowW + 48, 640)
  const width = PAD + bandW + LANE + PAD / 2
  const bandX = PAD
  const scx = bandX + bandW / 2 - (AUD_W + 64) / 2 // the stack sits left of centre, the Auditor right of it
  const stackX = scx - ROLE_W / 2

  const nodes: DiagramNode[] = []
  const you: Box = { x: scx - 84, y: 0, w: 168, h: 48 }
  nodes.push({ id: 'you', kind: 'you', ...you })
  const stackY = 96
  const roleBox = (i: number): Box => ({ x: stackX, y: stackY + i * (ROLE_H + GAP), w: ROLE_W, h: ROLE_H })
  const [policy, strat, mgr] = [roleBox(0), roleBox(1), roleBox(2)]
  nodes.push({ id: 's5', kind: 'role', role: 's5', ...policy })
  nodes.push({ id: 's4', kind: 'role', role: 's4', ...strat })
  nodes.push({ id: 's3', kind: 'role', role: 's3', ...mgr })
  const auditor: Box = { x: stackX + ROLE_W + 64, y: mgr.y + 40, w: AUD_W, h: ROLE_H }
  nodes.push({ id: 's3*', kind: 'role', role: 's3*', ...auditor })

  const band: Box = { x: bandX, y: auditor.y + auditor.h + 48, w: bandW, h: 60 }
  nodes.push({ id: 's2', kind: 'band', role: 's2', ...band })

  const frameY = band.y + band.h + 24
  const innerY = frameY + 22
  let innerH: number
  const childBoxes: { id: string; box: Box }[] = []
  let leaf: Box | null = null
  if (n === 0) {
    // A leaf unit: one Workers node, the unit's own work. No frame around it.
    leaf = { x: scx - ROLE_W / 2, y: frameY, w: ROLE_W, h: ROLE_H + 12 }
    innerH = leaf.h
  } else {
    for (let r = 0; r < rows; r++) {
      const row = kids.slice(r * perRow, (r + 1) * perRow)
      const w = row.length * CHILD_W + (row.length - 1) * CHILD_GAP
      const x0 = bandX + (bandW - w) / 2
      row.forEach((id, i) => childBoxes.push({ id, box: { x: x0 + i * (CHILD_W + CHILD_GAP), y: innerY + r * (CHILD_H + ROW_GAP), w: CHILD_W, h: CHILD_H } }))
    }
    innerH = rows * CHILD_H + (rows - 1) * ROW_GAP
  }
  const frame: Box = leaf ? { x: bandX, y: frameY, w: bandW, h: innerH } : { x: bandX, y: frameY, w: bandW, h: innerH + 22 + 34 }
  if (!leaf) nodes.push({ id: 'workers', kind: 'frame', count: n, viable: kids.filter((c) => s.units[c]?.kind === 'viable').length, ...frame })
  if (leaf) nodes.push({ id: 'leaf', kind: 'role', role: 'leaf', ...leaf })
  for (const c of childBoxes) nodes.push({ id: `child:${c.id}`, kind: 'child', unitId: c.id, ...c.box })
  const env: Box = { x: bandX, y: frame.y + frame.h + 16, w: bandW, h: 44 }
  nodes.push({ id: 'env', kind: 'env', ...env })

  // ---------------------------------------------------------------- edges
  const edges: DiagramEdge[] = []
  const midY = (b: Box) => b.y + b.h / 2
  edges.push({ id: 'you', d: rounded([[scx, you.y + you.h], [scx, policy.y]]), style: 'solid' })
  const arc = (a: Box, b: Box) => `M ${stackX} ${midY(a)} C ${stackX - 30} ${midY(a)} ${stackX - 30} ${midY(b)} ${stackX} ${midY(b)}`
  edges.push({ id: 's5-s4', d: arc(policy, strat), style: 'solid' })
  edges.push({ id: 's4-s3', d: arc(strat, mgr), style: 'solid' })
  const acx = auditor.x + auditor.w / 2
  edges.push({ id: 'audit', d: rounded([[stackX + ROLE_W, midY(mgr) - 8], [acx, midY(mgr) - 8], [acx, auditor.y]]), style: 'solid' })
  edges.push({
    id: 'inspect',
    d: leaf ? rounded([[acx, auditor.y + auditor.h], [acx, midY(leaf)], [leaf.x + leaf.w, midY(leaf)]]) : rounded([[acx, auditor.y + auditor.h], [acx, frame.y]]),
    style: 'dashed',
  })
  const bandMid = midY(band)
  if (leaf) {
    edges.push({ id: 'cmd', d: rounded([[scx, mgr.y + mgr.h], [scx, leaf.y]]), style: 'solid' })
  } else {
    // Manager ↔ each child: down the channel, across behind the Coordinator band, down to the circle.
    for (const { id, box } of childBoxes) {
      const cx = box.x + box.w / 2
      const top = box.y + (box.w - CIRCLE) / 2 + 4
      edges.push({ id: `cmd:${id}`, d: rounded([[scx, mgr.y + mgr.h], [scx, bandMid], [cx - 14, bandMid], [cx - 14, top]]), style: 'solid' })
      edges.push({ id: `co:${id}`, d: rounded([[cx + 14, band.y + band.h], [cx + 14, top]]), style: 'dashed' })
    }
    // Interfaces between children run through the Coordinator, never directly.
    const at = Object.fromEntries(childBoxes.map((c) => [c.id, c.box]))
    for (const i of Object.values(s.interfaces)) {
      if (i.via !== u?.id) continue
      const p = at[i.spec.provider]
      for (const c of i.spec.consumers ?? []) {
        const q = at[c]
        if (!p || !q) continue
        const py = p.y + 34
        const qy = q.y + 34
        const px = p.x + p.w / 2 + (q.x > p.x ? 30 : -30)
        const qx = q.x + q.w / 2 + (q.x > p.x ? -30 : 30)
        edges.push({ id: `if:${i.spec.id}:${c}`, d: `M ${px} ${py} C ${px} ${band.y + band.h} ${qx} ${band.y + band.h} ${qx} ${qy}`, style: 'iface' })
      }
    }
  }
  // The alarm line: from the Workers, up the right-hand lane, into You.
  const lane = bandX + bandW + LANE / 2
  edges.push({
    id: 'alarm',
    d: leaf
      ? rounded([[leaf.x + leaf.w, leaf.y + 20], [lane, leaf.y + 20], [lane, you.y + you.h / 2], [you.x + you.w, you.y + you.h / 2]], 16)
      : rounded([[frame.x + frame.w, frame.y + 28], [lane, frame.y + 28], [lane, you.y + you.h / 2], [you.x + you.w, you.y + you.h / 2]], 16),
    style: 'alarm',
  })

  return { width, height: env.y + env.h + 8, nodes, edges }
}
