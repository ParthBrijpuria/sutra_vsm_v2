import { memo, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { Node, NodeProps } from '@xyflow/react'
import type { DiagramPulse } from '@/model/vsm'
import { cn } from '@/lib/utils'
import { EffectsContext, prefersReducedMotion } from './effects'
import type { DiagramEdge } from './layout'
import { TONE_COLOR } from './nodes'

/** How long a pulse's label stays readable (decision 20). */
export const LABEL_MS = 2200
/** At most this many pulses in flight; the oldest give way. */
const MAX_LIVE = 14

export type PulsesNodeT = Node<{ w: number; h: number; edges: DiagramEdge[]; at: string }, 'pulses'>

/**
 * The layer above the diagram where messages travel: a dot runs along its edge and the edge's
 * label sits at the middle of the line for about two seconds. Driven by the effect bus, so a
 * pulse never re-renders the diagram. Under prefers-reduced-motion the label appears without
 * the moving dot.
 */
export const PulsesNode = memo(function PulsesNode({ data }: NodeProps<PulsesNodeT>) {
  const bus = useContext(EffectsContext)
  const [live, setLive] = useState<DiagramPulse[]>([])
  const paths = useRef(new Map<string, string>())
  paths.current = new Map(data.edges.map((e) => [e.id, e.d]))

  useEffect(() => {
    if (!bus) return
    return bus.on(({ pulse, clear }) => {
      if (clear) return setLive([])
      if (!pulse || !paths.current.has(pulse.edge)) return
      // One label per edge: a newer message on the same line replaces the older one.
      setLive((xs) => [...xs.filter((x) => x.edge !== pulse.edge), pulse].slice(-MAX_LIVE))
    })
  }, [bus])

  // Another unit's diagram (drilled elsewhere) starts quiet.
  useEffect(() => setLive([]), [data.at])

  const done = (key: string) => setLive((xs) => xs.filter((x) => x.key !== key))

  return (
    <div className="pointer-events-none relative" style={{ width: data.w, height: data.h }} data-testid="vsm-pulses">
      {live.map((p) => (
        <Pulse key={p.key} p={p} d={paths.current.get(p.edge)!} onDone={done} />
      ))}
    </div>
  )
})

const ease = (k: number) => (k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2)

function Pulse({ p, d, onDone }: { p: DiagramPulse; d: string; onDone: (key: string) => void }) {
  const bus = useContext(EffectsContext)
  const path = useRef<SVGPathElement>(null)
  const dot = useRef<SVGGElement>(null)
  const streak = useRef<SVGPathElement>(null)
  const [mid, setMid] = useState<{ x: number; y: number } | null>(null)
  const [shown, setShown] = useState(false)
  const [still] = useState(prefersReducedMotion)
  const color = TONE_COLOR[p.tone]

  useLayoutEffect(() => {
    const el = path.current
    if (!el) return
    const len = el.getTotalLength()
    const m = el.getPointAtLength(len / 2)
    setMid({ x: m.x, y: m.y })
    const timers: ReturnType<typeof setTimeout>[] = []
    let raf = 0
    const arrive = () => {
      if (p.flash) bus?.flash({ key: p.key, node: p.flash, tone: p.tone })
    }
    timers.push(setTimeout(() => setShown(true), p.delay))
    timers.push(setTimeout(() => onDone(p.key), p.delay + LABEL_MS))
    if (still) {
      timers.push(setTimeout(arrive, p.delay))
    } else {
      const dur = Math.min(1100, Math.max(520, len * 1.7))
      const start = performance.now() + p.delay
      const frame = (t: number) => {
        const k = Math.min(1, Math.max(0, (t - start) / dur))
        const e = ease(k)
        const at = (p.reverse ? 1 - e : e) * len
        const pt = el.getPointAtLength(at)
        const g = dot.current
        if (g) {
          g.setAttribute('transform', `translate(${pt.x} ${pt.y})`)
          g.style.opacity = t < start ? '0' : k < 0.9 ? '1' : String((1 - k) * 10)
        }
        const s = streak.current
        if (s) {
          // A short bright stretch of the line trailing the dot.
          const tail = 36
          const from = p.reverse ? at : Math.max(0, at - tail)
          s.style.strokeDasharray = `${Math.min(tail, p.reverse ? len - at : at)} ${len + tail}`
          s.style.strokeDashoffset = String(-from)
          s.style.opacity = t < start ? '0' : String(0.75 * (1 - k * k))
        }
        if (k < 1) raf = requestAnimationFrame(frame)
        else arrive()
      }
      raf = requestAnimationFrame(frame)
    }
    return () => {
      cancelAnimationFrame(raf)
      timers.forEach(clearTimeout)
    }
    // A pulse runs once.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <>
      <svg className="absolute inset-0 overflow-visible" width="100%" height="100%" aria-hidden>
        <path ref={path} d={d} fill="none" stroke="none" />
        {!still && (
          <>
            <path ref={streak} d={d} fill="none" stroke={color} strokeWidth={2.5} strokeLinecap="round" style={{ opacity: 0 }} />
            <g ref={dot} style={{ opacity: 0 }} data-testid="pulse-dot">
              <circle r={9} fill={color} opacity={0.16} />
              <circle r={4.5} fill={color} stroke="var(--panel)" strokeWidth={1.5} />
            </g>
          </>
        )}
      </svg>
      {mid && (
        <div
          className={cn(
            'absolute flex max-w-[240px] -translate-x-1/2 -translate-y-1/2 items-center gap-1.5 rounded-full border bg-panel px-2 py-[3px] text-[11px] leading-4 whitespace-nowrap shadow-sm transition-opacity duration-300',
            p.tone === 'signal' && 'border-[color-mix(in_oklch,var(--state-failed)_45%,var(--border))] text-[var(--state-failed)]',
            shown ? 'opacity-100' : 'opacity-0',
          )}
          style={{ left: mid.x, top: mid.y, animation: shown ? `sutra-label-out 400ms ease-in ${LABEL_MS - 400}ms forwards` : undefined }}
          data-testid="pulse-label"
          data-edge={p.edge}
          data-tone={p.tone}
        >
          <span className="size-1.5 shrink-0 rounded-full" style={{ background: color }} aria-hidden />
          <span className="truncate">{p.label}</span>
        </div>
      )}
    </>
  )
}
