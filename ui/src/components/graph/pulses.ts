import type { SutraEvent } from '@/model/events'
import type { SutraState } from '@/model/state'

export type PulseTone = 'neutral' | 'info' | 'good' | 'warn' | 'signal' | 'change'

export interface EdgePulse {
  kind: 'edge'
  key: string
  /** `t:<child>` for a parent→child edge, `i:<interface>:<consumer>` for an interface edge. */
  edge: string
  /** Along the edge's drawn direction (parent→child, provider→consumer) or against it. */
  reverse: boolean
  /** Only the part of a tree edge between the child and the parent's S2 hub. */
  hubOnly?: boolean
  tone: PulseTone
  delay: number
  duration: number
}

export interface NodeFlash {
  kind: 'flash'
  key: string
  unit: string
  tone: PulseTone
  delay: number
}

export type GraphEffect = EdgePulse | NodeFlash

type Listener = (fx: GraphEffect) => void

/** A tiny pub/sub so edges and nodes animate effects without re-rendering the whole graph. */
export class EffectBus {
  private listeners = new Set<Listener>()
  on(l: Listener) {
    this.listeners.add(l)
    return () => {
      this.listeners.delete(l)
    }
  }
  emit(fx: GraphEffect) {
    for (const l of this.listeners) l(fx)
  }
}

const DUR = 900

/** Which pulses an event sends along the graph (Q49: message pulses, algedonic pulse to the root). */
export function effectsFor(e: SutraEvent, s: SutraState): GraphEffect[] {
  const key = (suffix: string) => `${e.seq}:${suffix}`
  const parentOf = (id: string | null | undefined) => (id ? (s.units[id]?.parentId ?? null) : null)
  const down = (child: string, tone: PulseTone, delay = 0): EdgePulse => ({
    kind: 'edge',
    key: key(`d${child}`),
    edge: `t:${child}`,
    reverse: false,
    tone,
    delay,
    duration: DUR,
  })
  const up = (child: string, tone: PulseTone, delay = 0, hubOnly = false): EdgePulse => ({
    kind: 'edge',
    key: key(`u${child}${hubOnly ? 'h' : ''}`),
    edge: `t:${child}`,
    reverse: true,
    hubOnly,
    tone,
    delay,
    duration: hubOnly ? DUR * 0.6 : DUR,
  })
  const flash = (unit: string, tone: PulseTone, delay = 0): NodeFlash => ({ kind: 'flash', key: key(`f${unit}`), unit, tone, delay })

  switch (e.type) {
    case 'contract_signed': {
      const id = e.contract.unit_id
      return parentOf(id) ? [down(id, 'neutral')] : []
    }
    case 'deliverable_submitted':
      return e.unit_id ? [flash(e.unit_id, 'info')] : []
    case 'audit_completed': {
      const subject = e.result.unit_id
      const out: GraphEffect[] = [flash(subject, e.result.passed ? 'good' : 'warn')]
      if (e.unit_id && e.unit_id !== subject && parentOf(subject) === e.unit_id) out.push(up(subject, e.result.passed ? 'good' : 'warn'))
      return out
    }
    case 'check_recorded':
      if (e.level === 'parent' && e.unit_id && parentOf(e.unit_id)) return [up(e.unit_id, e.passed ? 'good' : 'warn')]
      return []
    case 'rework_routed':
      return parentOf(e.to_unit_id) === e.from_unit_id ? [down(e.to_unit_id, 'warn'), flash(e.to_unit_id, 'warn', DUR)] : []
    case 'board_decision_posted':
      return e.unit_id && parentOf(e.unit_id) === e.board_of ? [up(e.unit_id, 'neutral', 0, true)] : []
    case 'conflict_raised':
      return e.conflict.unit_ids.filter((id) => parentOf(id)).map((id) => up(id, 'warn', 0, true))
    case 's2_message_posted':
      return (e.delivered_to ?? []).filter((id) => parentOf(id)).map((id) => down(id, 'neutral'))
    case 'interface_published': {
      const i = s.interfaces[e.interface_id]
      if (!i) return []
      return (i.spec.consumers ?? []).map((c) => ({
        kind: 'edge' as const,
        key: key(`i${c}`),
        edge: `i:${i.spec.id}:${c}`,
        reverse: false,
        tone: e.valid ? ('good' as const) : ('warn' as const),
        delay: 0,
        duration: DUR * 1.6,
      }))
    }
    case 'unit_unblocked':
      return e.unit_id ? [flash(e.unit_id, 'info')] : []
    case 'algedonic_signal_raised': {
      // The signal bypasses every level: one red pulse per edge, all the way to the root.
      if (!e.unit_id) return []
      const out: GraphEffect[] = [flash(e.unit_id, 'signal')]
      let cur = e.unit_id
      let delay = 0
      while (parentOf(cur)) {
        out.push({ ...up(cur, 'signal', delay), duration: 520 })
        delay += 480
        cur = parentOf(cur)!
      }
      out.push(flash(cur, 'signal', delay))
      return out
    }
    case 'change_routed': {
      const to = e.route.to_existing_child
      return to && parentOf(to) === e.route.at_unit_id ? [down(to, 'change')] : [flash(e.route.at_unit_id, 'change')]
    }
    case 'unit_created':
      return e.parent_id ? [down(e.unit_id!, 'info', 380)] : []
    case 'approval_requested':
      return e.unit_id ? [flash(e.unit_id, 'warn')] : []
    case 'split_decided':
      return e.unit_id && parentOf(e.unit_id) === e.decided_by
        ? [down(e.unit_id, e.verdict.verdict === 'approve' ? 'good' : 'warn')]
        : []
    default:
      return []
  }
}

export const TONE_VAR: Record<PulseTone, string> = {
  neutral: 'var(--foreground)',
  info: 'var(--state-working)',
  good: 'var(--state-final)',
  warn: 'var(--state-blocked)',
  signal: 'var(--state-failed)',
  change: 'var(--state-delivered)',
}
