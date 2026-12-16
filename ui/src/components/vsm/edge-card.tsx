import { useMemo } from 'react'
import type { SutraEvent } from '@/model/events'
import type { SutraState } from '@/model/state'
import { edgeHistory } from '@/model/vsm'
import { TONE_COLOR } from './nodes'

export interface EdgeHover {
  edge: string
  /** The pointer, in client coordinates. */
  x: number
  y: number
}

const ROLE_NAME: Record<string, string> = { you: 'You', s5: 'Policy', s4: 'Strategist', s3: 'Manager', 's3*': 'Auditor', s2: 'Coordinator' }

/** What a line of `at`'s diagram connects, in plain words. */
export function edgeTitle(edge: string, s: SutraState, at: string): string {
  const t = (id: string) => s.units[id]?.title ?? id
  const [kind, a, b] = edge.split(':')
  switch (kind) {
    case 'you':
      return 'You ↔ Policy'
    case 's5-s4':
      return 'Policy ↔ Strategist'
    case 's4-s3':
      return 'Strategist ↔ Manager'
    case 'audit':
      return 'Manager ↔ Auditor'
    case 'inspect':
      return 'Auditor → Workers'
    case 'cmd':
      return a ? `Manager ↔ ${t(a)}` : `Manager ↔ ${t(at)}'s Workers`
    case 'co':
      return `Coordinator ↔ ${t(a)}`
    case 'if': {
      const i = s.interfaces[a]
      return i ? `${i.spec.name}: ${t(i.spec.provider)} → ${t(b)}` : 'Interface'
    }
    case 'alarm':
      return 'Alarm line → You'
    default:
      return ROLE_NAME[edge] ?? edge
  }
}

function clock(ts: string) {
  const d = new Date(ts)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

/** The recent messages on a hovered line, in full (decision 20). */
export function EdgeCard({ hover, state, events, at, container }: { hover: EdgeHover; state: SutraState; events: readonly SutraEvent[]; at: string; container: React.RefObject<HTMLDivElement | null> }) {
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const history = useMemo(() => edgeHistory(events, state, at)[hover.edge] ?? [], [hover.edge, state.count, at])
  const box = container.current?.getBoundingClientRect()
  if (!box) return null
  const W = 300
  const x = Math.min(hover.x - box.left + 14, box.width - W - 8)
  const below = hover.y - box.top < box.height * 0.55
  return (
    <div
      role="tooltip"
      className="pointer-events-none absolute z-20 rounded-xl border bg-panel/95 p-3 shadow-lg backdrop-blur"
      style={{ width: W, left: Math.max(8, x), ...(below ? { top: hover.y - box.top + 16 } : { bottom: box.bottom - hover.y + 16 }) }}
      data-testid="edge-card"
      data-edge={hover.edge}
    >
      <div className="mb-2 text-[12px] font-semibold tracking-[-0.01em]">{edgeTitle(hover.edge, state, at)}</div>
      {history.length === 0 ? (
        <p className="text-[12px] text-muted-foreground">No messages on this line yet.</p>
      ) : (
        <ul className="space-y-2">
          {history.map((m) => (
            <li key={`${m.seq}-${m.text}`} className="flex gap-2 text-[12px] leading-[1.45]" data-testid="edge-message">
              <span className="mt-[6px] size-1.5 shrink-0 rounded-full" style={{ background: TONE_COLOR[m.tone] }} aria-hidden />
              <span className="min-w-0 flex-1">
                <span className="break-words">{m.text}</span>
                <span className="tabular ml-1.5 text-[11px] text-faint">{clock(m.ts)}</span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
