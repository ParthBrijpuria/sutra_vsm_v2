import type { Role } from '@/contracts/types'
import { auditCount, onlyUnchecked } from '@/lib/short'
import type { SutraEvent } from '@/model/events'
import type { SutraState } from '@/model/state'

/**
 * Scrubber marks (docs/vsm-view.md, decision 21): what happened along the timeline, coloured by kind.
 * Work is a bar per agent call (its span), approvals a bar until resolved; audits, rework, splits and
 * alarms are points. Positions are by event index, like the scrubber. Close marks cluster.
 */
export type MarkKind = 'work' | 'audit' | 'rework' | 'split' | 'approval' | 'alarm'

/** What clicking a mark selects: a role's panel, a unit's panel, or You (the approvals). */
export type MarkTarget = { kind: 'role'; unit: string; role: Role } | { kind: 'unit'; unit: string } | { kind: 'you'; unit: string }

export interface Mark {
  kind: MarkKind
  /** 1-based event index where it starts (the scrubber shows `i` events at that point). */
  i: number
  /** For spans (work, approval): the index where it ends; still running → the live end. */
  end?: number
  /** Undefined on an audit: something couldn't be checked, and nothing failed. */
  ok?: boolean
  label: string
  /** Units it involves, for the drill-in focus. */
  units: string[]
  target: MarkTarget
}

const ROLE_NAME: Record<Role, string> = { s5: 'Policy', s4: 'Strategist', s3: 'Manager', 's3*': 'Auditor', s2: 'Coordinator', leaf: 'Workers' }

export const MARK_COLOR: Record<MarkKind, string> = {
  work: 'var(--state-working)',
  audit: 'var(--state-final)',
  rework: 'var(--state-blocked)',
  split: 'var(--state-delivered)',
  approval: 'var(--state-blocked)',
  alarm: 'var(--state-failed)',
}
const FAIL_COLOR = 'var(--state-failed)'
export const MARK_NAME: Record<MarkKind, string> = {
  work: 'call',
  audit: 'audit',
  rework: 'rework',
  split: 'split',
  approval: 'approval',
  alarm: 'alarm',
}
/** A cluster takes the look of its most telling member. */
const PRIORITY: MarkKind[] = ['alarm', 'audit', 'rework', 'approval', 'split', 'work']

export const markColor = (m: Pick<Mark, 'kind' | 'ok'>) => (m.kind === 'audit' && !m.ok ? (m.ok === false ? FAIL_COLOR : 'var(--state-blocked)') : MARK_COLOR[m.kind])

/** Every mark of a project's events. `head` gives the names (units that exist by the end). */
export function scrubberMarks(events: readonly SutraEvent[], head: SutraState | null): Mark[] {
  const root = head?.project.rootUnitId ?? 'u-root'
  const title = (id: string | null | undefined) => (id ? (head?.units[id]?.title ?? id) : 'the project')
  const marks: Mark[] = []
  const calls = new Map<string, Mark>()
  const approvals = new Map<string, Mark>()
  const total = events.length
  events.forEach((e, k) => {
    const i = k + 1
    switch (e.type) {
      case 'agent_call_started': {
        const unit = e.unit_id ?? root
        const m: Mark = { kind: 'work', i, end: total, label: `${ROLE_NAME[e.role]} of ${title(unit)}: ${e.purpose || 'working'}`, units: [unit], target: { kind: 'role', unit, role: e.role } }
        calls.set(e.call_id, m)
        marks.push(m)
        break
      }
      case 'agent_call_finished': {
        const m = calls.get(e.call_id)
        if (m) {
          m.end = i
          m.ok = e.ok
          if (!e.ok) m.label += ' (failed)'
        }
        break
      }
      case 'audit_completed': {
        const r = e.result
        const unit = e.unit_id ?? r.unit_id
        marks.push({
          kind: 'audit',
          i,
          ok: onlyUnchecked(r) ? undefined : r.passed,
          label: `${r.passed ? '✓ ' : onlyUnchecked(r) ? '' : '✗ '}audit of ${title(r.unit_id)} ${r.passed ? 'passed' : onlyUnchecked(r) ? "couldn't check everything:" : 'failed'} ${auditCount(r.results)}`,
          units: [...new Set([unit, r.unit_id])],
          target: { kind: 'role', unit, role: 's3*' },
        })
        break
      }
      case 'rework_routed':
        marks.push({
          kind: 'rework',
          i,
          label: `✗ rework → ${title(e.to_unit_id)}: ${e.reason}`,
          units: [...new Set([e.from_unit_id, e.to_unit_id])],
          target: { kind: 'role', unit: e.from_unit_id, role: 's3' },
        })
        break
      case 'split_decided': {
        const unit = e.unit_id ?? root
        const ok = e.verdict.verdict === 'approve'
        marks.push({
          kind: 'split',
          i,
          ok: e.verdict.again ? undefined : ok,
          label: ok ? `split of ${title(unit)} approved` : e.verdict.again ? `split plan of ${title(unit)} sent back` : `split of ${title(unit)} refused`,
          units: [...new Set([unit, e.decided_by])],
          target: { kind: 'role', unit: e.decided_by || unit, role: 's3' },
        })
        break
      }
      case 'unit_created':
        if (e.parent_id)
          marks.push({ kind: 'split', i, label: `${e.title} created in ${title(e.parent_id)}`, units: [e.unit_id ?? e.parent_id], target: { kind: 'unit', unit: e.unit_id ?? e.parent_id } })
        break
      case 'approval_requested': {
        const unit = e.unit_id ?? root
        const m: Mark = { kind: 'approval', i, end: total, label: `waits for you: ${e.title}`, units: [unit], target: { kind: 'you', unit } }
        approvals.set(e.approval_id, m)
        marks.push(m)
        break
      }
      case 'approval_resolved': {
        const m = approvals.get(e.approval_id)
        if (m) {
          m.end = i
          m.label = m.label.replace('waits for you', e.choice === 'closed' ? 'closed, no answer needed' : e.approved ? 'you approved' : 'you declined')
        }
        break
      }
      case 'algedonic_signal_raised': {
        const unit = e.unit_id ?? root
        marks.push({ kind: 'alarm', i, label: `alarm from ${title(unit)}: ${e.detail || e.trigger.replace(/_/g, ' ')}`, units: [unit], target: { kind: 'you', unit } })
        break
      }
    }
  })
  return marks
}

/** The unit and everything under it (by the head state, so units created later count too). */
export function subtreeOf(head: SutraState | null, at: string | null): ReadonlySet<string> | null {
  if (!head || !at || at === head.project.rootUnitId) return null // the root: everything is in focus
  const out = new Set<string>()
  const walk = (id: string) => {
    if (out.has(id)) return
    out.add(id)
    for (const c of head.units[id]?.children ?? []) walk(c)
  }
  walk(at)
  return out
}

export interface Cluster {
  lane: 'approval' | 'point' | 'work'
  marks: Mark[]
  /** Fractions of the track. */
  from: number
  to: number
  bright: boolean
  lead: Mark
}

/** Group marks that would overlap at this track width (in px): points within `gap`, spans that touch. */
export function clusterMarks(marks: readonly Mark[], total: number, width: number, focus: ReadonlySet<string> | null, gap = 7): Cluster[] {
  if (total === 0) return []
  const px = Math.max(1, width) / total
  const out: Cluster[] = []
  const lanes: Record<Cluster['lane'], Mark[]> = { approval: [], point: [], work: [] }
  for (const m of marks) lanes[m.kind === 'work' ? 'work' : m.kind === 'approval' ? 'approval' : 'point'].push(m)
  for (const lane of ['approval', 'point', 'work'] as const) {
    const list = [...lanes[lane]].sort((a, b) => a.i - b.i)
    let cur: { marks: Mark[]; from: number; to: number } | null = null
    const flush = () => {
      if (!cur) return
      const lead = [...cur.marks].sort((a, b) => PRIORITY.indexOf(a.kind) - PRIORITY.indexOf(b.kind) || Number(a.ok !== false) - Number(b.ok !== false))[0]
      out.push({
        lane,
        marks: cur.marks,
        from: cur.from / total,
        to: cur.to / total,
        bright: !focus || cur.marks.some((m) => m.units.some((u) => focus.has(u))),
        lead,
      })
    }
    for (const m of list) {
      const end = lane === 'point' ? m.i : Math.max(m.i, m.end ?? m.i)
      if (cur && (m.i - cur.to) * px < (lane === 'point' ? gap : 2)) {
        cur.marks.push(m)
        cur.to = Math.max(cur.to, end)
      } else {
        flush()
        cur = { marks: [m], from: m.i, to: end }
      }
    }
    flush()
  }
  return out
}

export function clusterLabel(c: Cluster): string {
  if (c.marks.length === 1) return c.lead.label
  const counts = new Map<string, number>()
  for (const m of c.marks) {
    const name = m.kind === 'audit' ? (m.ok ? 'audit passed' : 'audit failed') : MARK_NAME[m.kind]
    counts.set(name, (counts.get(name) ?? 0) + 1)
  }
  return `${c.marks.length} marks: ${[...counts].map(([k, n]) => `${n} ${k}${n === 1 || k.endsWith('ed') ? '' : 's'}`).join(', ')}`
}
