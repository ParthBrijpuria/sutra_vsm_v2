import { memo, useContext, useEffect, useRef, useState, type RefObject } from 'react'
import { useInternalNode, type Edge, type EdgeProps } from '@xyflow/react'
import { HUB_DY, NODE_H, NODE_W } from './layout'
import { EffectsContext } from './context'
import { type EdgePulse, TONE_VAR } from './pulses'
import { prefersReducedMotion } from './use-tween'

type XY = { x: number; y: number }

function useCorner(id: string): XY | null {
  const n = useInternalNode(id)
  return n ? n.internals.positionAbsolute : null
}

/** Parent bottom → S2 hub → across → child top, with rounded corners. */
export function treePath(p: XY, c: XY): string {
  const sx = p.x + NODE_W / 2
  const sy = p.y + NODE_H
  const hubY = sy + HUB_DY
  const ex = c.x + NODE_W / 2
  const ey = c.y
  const dx = ex - sx
  if (Math.abs(dx) < 1) return `M ${sx} ${sy} L ${ex} ${ey}`
  const dir = Math.sign(dx)
  const r = Math.max(0, Math.min(14, Math.abs(dx) / 2, (ey - hubY) / 2, HUB_DY))
  return [
    `M ${sx} ${sy}`,
    `L ${sx} ${hubY - r}`,
    `Q ${sx} ${hubY} ${sx + dir * r} ${hubY}`,
    `L ${ex - dir * r} ${hubY}`,
    `Q ${ex} ${hubY} ${ex} ${hubY + r}`,
    `L ${ex} ${ey}`,
  ].join(' ')
}

export const IFACE_OFFSET = 52

/** Provider top → curve up into the parent's S2 hub → curve down into the consumer. Siblings never link directly. */
export function interfacePath(provider: XY, consumer: XY, parent: XY): string {
  const hub = { x: parent.x + NODE_W / 2, y: parent.y + NODE_H + HUB_DY }
  const pc = provider.x + NODE_W / 2
  const cc = consumer.x + NODE_W / 2
  // Each end sits on the side of its card that faces the hub.
  const px = pc + (pc > hub.x ? -IFACE_OFFSET : pc < hub.x ? IFACE_OFFSET : -IFACE_OFFSET)
  const cx = cc + (cc > hub.x ? -IFACE_OFFSET : cc < hub.x ? IFACE_OFFSET : IFACE_OFFSET)
  const py = provider.y - 2
  const cy = consumer.y - 2
  const inSide = px < hub.x ? -1 : 1
  const outSide = cx < hub.x ? -1 : 1
  const h1 = { x: hub.x + inSide * 9, y: hub.y }
  const h2 = { x: hub.x + outSide * 9, y: hub.y }
  const lift = Math.max(24, (py - hub.y) * 0.55)
  return [
    `M ${px} ${py}`,
    `C ${px} ${py - lift} ${h1.x + inSide * 40} ${h1.y} ${h1.x} ${h1.y}`,
    `L ${h2.x} ${h2.y}`,
    `C ${h2.x + outSide * 40} ${h2.y} ${cx} ${cy - lift} ${cx} ${cy}`,
  ].join(' ')
}

// ------------------------------------------------------------------ pulses

function usePulses(edgeId: string) {
  const bus = useContext(EffectsContext)
  const [pulses, setPulses] = useState<EdgePulse[]>([])
  useEffect(() => {
    if (!bus) return
    return bus.on((fx) => {
      if (fx.kind === 'edge' && fx.edge === edgeId) setPulses((p) => [...p.filter((x) => x.key !== fx.key), fx])
    })
  }, [bus, edgeId])
  const done = (key: string) => setPulses((p) => p.filter((x) => x.key !== key))
  return { pulses, done }
}

function Pulse({ pathRef, pulse, onDone }: { pathRef: RefObject<SVGPathElement | null>; pulse: EdgePulse; onDone: () => void }) {
  const g = useRef<SVGGElement>(null)
  const doneRef = useRef(onDone)
  doneRef.current = onDone
  useEffect(() => {
    if (prefersReducedMotion()) {
      const t = setTimeout(() => doneRef.current(), 10)
      return () => clearTimeout(t)
    }
    let raf = 0
    const start = performance.now() + pulse.delay
    const frame = (now: number) => {
      const path = pathRef.current
      const el = g.current
      if (!path || !el) return
      const t = (now - start) / pulse.duration
      if (t < 0) {
        el.style.opacity = '0'
        raf = requestAnimationFrame(frame)
        return
      }
      if (t >= 1) {
        doneRef.current()
        return
      }
      const total = path.getTotalLength()
      // Ease in-out, so the pulse leaves and arrives gently.
      const k = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2
      // A tree edge starts at the parent; its first HUB_DY pixels lead to the S2 hub.
      const a = pulse.hubOnly ? HUB_DY : 0
      const b = total
      const along = pulse.reverse ? b - (b - a) * k : a + (b - a) * k
      const pt = path.getPointAtLength(Math.max(0, Math.min(total, along)))
      el.setAttribute('transform', `translate(${pt.x} ${pt.y})`)
      el.style.opacity = String(Math.min(1, t * 6, (1 - t) * 6))
      raf = requestAnimationFrame(frame)
    }
    raf = requestAnimationFrame(frame)
    return () => cancelAnimationFrame(raf)
  }, [pathRef, pulse])
  const color = TONE_VAR[pulse.tone]
  const big = pulse.tone === 'signal'
  return (
    <g ref={g} style={{ opacity: 0 }} pointerEvents="none">
      <circle r={big ? 11 : 8} fill={color} opacity={big ? 0.22 : 0.16} />
      <circle r={big ? 4.5 : 3.25} fill={color} />
    </g>
  )
}

// ------------------------------------------------------------------ edges

export type TreeEdgeData = { active: boolean; muted: boolean; failed: boolean; created: boolean }
export type TreeEdgeType = Edge<TreeEdgeData, 'tree'>

export const TreeEdge = memo(function TreeEdge({ id, source, target, data }: EdgeProps<TreeEdgeType>) {
  const p = useCorner(source)
  const c = useCorner(target)
  const ref = useRef<SVGPathElement>(null)
  const { pulses, done } = usePulses(id)
  if (!p || !c) return null
  const d = treePath(p, c)
  return (
    <g className="sutra-tree-edge" data-active={data?.active || undefined} data-failed={data?.failed || undefined}>
      <path
        ref={ref}
        d={d}
        fill="none"
        className="transition-[stroke,opacity] duration-500"
        stroke={data?.failed ? 'var(--state-failed)' : 'var(--edge)'}
        strokeOpacity={data?.muted ? 0.45 : 1}
        strokeWidth={1.25}
        strokeLinecap="round"
      />
      {data?.active && (
        <path d={d} fill="none" stroke="var(--state-working)" strokeWidth={1.25} strokeDasharray="2 10" strokeLinecap="round" className="sutra-flow" opacity={0.7} />
      )}
      {pulses.map((pl) => (
        <Pulse key={pl.key} pathRef={ref} pulse={pl} onDone={() => done(pl.key)} />
      ))}
    </g>
  )
})

export type InterfaceEdgeData = { parent: string; published: boolean; valid: boolean; name: string; blocked: boolean }
export type InterfaceEdgeType = Edge<InterfaceEdgeData, 'iface'>

export const InterfaceEdge = memo(function InterfaceEdge({ id, source, target, data }: EdgeProps<InterfaceEdgeType>) {
  const p = useCorner(source)
  const c = useCorner(target)
  const parent = useCorner(data?.parent ?? '')
  const ref = useRef<SVGPathElement>(null)
  const { pulses, done } = usePulses(id)
  if (!p || !c || !parent) return null
  const d = interfacePath(p, c, parent)
  const color = data?.published ? (data.valid ? 'var(--state-accepted)' : 'var(--state-failed)') : 'var(--faint)'
  return (
    <g className="sutra-iface-edge">
      <title>{`${data?.name ?? 'Interface'}${data?.published ? ' · published' : ' · not yet published'}`}</title>
      <path
        ref={ref}
        d={d}
        fill="none"
        stroke={color}
        strokeWidth={1.25}
        strokeDasharray="4 4"
        strokeLinecap="round"
        className={data?.published ? 'sutra-march' : undefined}
        style={{ transition: 'stroke 400ms' }}
      />
      <IfaceEnd d={d} color={color} />
      {pulses.map((pl) => (
        <Pulse key={pl.key} pathRef={ref} pulse={pl} onDone={() => done(pl.key)} />
      ))}
    </g>
  )
})

/** A small arrowhead where the interface arrives at the consumer. */
function IfaceEnd({ d, color }: { d: string; color: string }) {
  const nums = d.trim().split(/[\s,]+/).filter((t) => !/[A-Za-z]/.test(t)).map(Number)
  const ex = nums[nums.length - 2]
  const ey = nums[nums.length - 1]
  return <path d={`M ${ex - 3.5} ${ey - 6} L ${ex} ${ey - 0.5} L ${ex + 3.5} ${ey - 6}`} fill="none" stroke={color} strokeWidth={1.25} strokeLinecap="round" strokeLinejoin="round" />
}

export const edgeTypes = { tree: TreeEdge, iface: InterfaceEdge }
