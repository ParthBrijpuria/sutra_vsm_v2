import type ELKType from 'elkjs/lib/elk.bundled.js'
import type { SutraState } from '@/model/state'

export const NODE_W = 248
export const NODE_H = 112
/** How far below a parent card its S2 hub sits (interface edges route through it). */
export const HUB_DY = 26

export type Positions = Record<string, { x: number; y: number }>

// ELK is 1.6 MB: load it with the first layout, not with the app.
let elk: Promise<InstanceType<typeof ELKType>> | null = null
const getElk = () => (elk ??= import('elkjs/lib/elk.bundled.js').then((m) => new m.default()))

/** A stable key for the tree's shape: layout only reruns when this changes. */
export function structureKey(s: SutraState): string {
  return s.unitOrder
    .filter((id) => s.units[id]?.createdSeq !== undefined)
    .map((id) => `${id}<${s.units[id].parentId ?? ''}`)
    .join('|')
}

/** Top-down tree layout. Children keep their creation order left to right. */
export async function layoutTree(s: SutraState): Promise<Positions> {
  const ids = s.unitOrder.filter((id) => s.units[id])
  if (ids.length === 0) return {}
  const graph = {
    id: 'root',
    layoutOptions: {
      'elk.algorithm': 'layered',
      'elk.direction': 'DOWN',
      'elk.layered.spacing.nodeNodeBetweenLayers': '84',
      'elk.spacing.nodeNode': '36',
      'elk.layered.nodePlacement.strategy': 'BRANDES_KOEPF',
      'elk.layered.nodePlacement.bk.fixedAlignment': 'BALANCED',
      'elk.layered.considerModelOrder.strategy': 'NODES_AND_EDGES',
      'elk.layered.crossingMinimization.forceNodeModelOrder': 'true',
      'elk.edgeRouting': 'ORTHOGONAL',
      'elk.padding': '[top=0,left=0,bottom=0,right=0]',
    },
    children: ids.map((id) => ({ id, width: NODE_W, height: NODE_H })),
    edges: ids
      .filter((id) => s.units[id].parentId && s.units[s.units[id].parentId!])
      .map((id) => ({ id: `e-${id}`, sources: [s.units[id].parentId!], targets: [id] })),
  }
  const res = await (await getElk()).layout(graph)
  const out: Positions = {}
  for (const c of res.children ?? []) out[c.id] = { x: c.x ?? 0, y: c.y ?? 0 }
  return centreParents(s, out)
}

/**
 * ELK's balanced placement can leave a parent slightly off its children's centre;
 * for a tree, centring each parent over its children reads more calmly.
 */
function centreParents(s: SutraState, pos: Positions): Positions {
  const visit = (id: string) => {
    const kids = s.units[id].children.filter((c) => pos[c])
    kids.forEach(visit)
    if (kids.length > 0 && pos[id]) {
      const xs = kids.map((k) => pos[k].x)
      const mid = (Math.min(...xs) + Math.max(...xs)) / 2
      // Only nudge when siblings don't overlap the moved parent at its depth.
      const depth = s.units[id].depth
      const clash = Object.keys(pos).some(
        (o) => o !== id && s.units[o]?.depth === depth && Math.abs(pos[o].x - mid) < NODE_W + 24,
      )
      if (!clash) pos[id] = { ...pos[id], x: mid }
    }
  }
  const root = s.project.rootUnitId
  if (root && pos[root]) visit(root)
  return pos
}
