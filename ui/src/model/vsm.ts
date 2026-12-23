import type { AuditResult, Role } from '@/contracts/types'
import { LIMIT_LABEL, REMEDY_LABEL } from './labels'
import { auditCount, criterionStatus, onlyUnchecked } from '@/lib/short'
import type { SutraEvent } from './events'
import type { ActiveCall, ApprovalModel, SutraState, UnitModel } from './state'

/**
 * The VSM view's model (docs/vsm-view.md): what each role is for, what it's doing now, and which
 * edge of a unit's diagram each event travels along. Pure functions over the fold, so live and
 * replay draw the same thing.
 */

// ------------------------------------------------------------------ roles

export const ROLE_INFO: Record<Role, { name: string; code: string; purpose: string }> = {
  s5: { name: 'Policy', code: 'S5', purpose: 'sets identity and policy, answers your questions' },
  s4: { name: 'Strategist', code: 'S4', purpose: 'looks ahead and advises' },
  s3: { name: 'Manager', code: 'S3', purpose: 'plans, signs contracts, integrates, routes rework' },
  's3*': { name: 'Auditor', code: 'S3*', purpose: 'checks work against the contract' },
  s2: { name: 'Coordinator', code: 'S2', purpose: 'keeps sibling units in step' },
  leaf: { name: 'Workers', code: 'S1', purpose: 'do the work, or are the child units' },
}

/** Top to bottom, as the role lights read on a child circle. */
export const ROLE_ORDER: Role[] = ['s5', 's4', 's3', 's3*', 's2', 'leaf']

export type Tone = 'neutral' | 'info' | 'good' | 'bad' | 'warn' | 'signal' | 'change'

/** An audit in a few words: "✓ Notes passed 2/2", "✗ Notes failed c2" or "Notes: couldn't check c2". */
function auditOutcome(r: AuditResult, who: string): { text: string; tone: Tone } {
  if (r.passed) return { text: `✓ ${who}passed ${auditCount(r.results)}`, tone: 'good' }
  const ids = (status: string) => r.results.filter((x) => criterionStatus(x) === status).map((x) => x.criterion_id).join(', ')
  if (onlyUnchecked(r)) return { text: `${who && `${who.trim()}: `}couldn't check ${ids('unverified')}`, tone: 'warn' }
  return { text: `✗ ${who}failed ${ids('failed') || 'audit'}`, tone: 'bad' }
}

/** What a role just did, shown as a chip on its node for a few seconds ("✓ passed 6/6"). */
export interface Outcome {
  seq: number
  ts: string
  text: string
  tone: Tone
}

const clip = (s: string, n = 48) => {
  const t = s.replace(/\s+/g, ' ').trim()
  return t.length > n ? `${t.slice(0, n - 1).trimEnd()}…` : t
}
const title = (s: SutraState, id: string | null | undefined) => (id ? (s.units[id]?.title ?? id) : '')
const parentOf = (s: SutraState, id: string | null | undefined) => (id ? (s.units[id]?.parentId ?? null) : null)
/** A contract_signed that isn't the unit's first contract. */
const isRevision = (s: SutraState, id: string | null | undefined, seq: number) =>
  (s.units[id ?? '']?.contractVersions.findIndex((v) => v.seq === seq) ?? 0) > 0
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

// ------------------------------------------------------------------ whose functions act

/**
 * The unit whose S2–S5 act for `id`: itself when it is a viable system, else its nearest viable
 * ancestor, else itself (a worker with none above it). Only kind and parent links decide, at any depth.
 */
export function functionsOf(s: SutraState, id: string): string {
  let cur: string | null = id
  const seen = new Set<string>()
  while (cur && s.units[cur] && !seen.has(cur)) {
    if (s.units[cur].kind === 'viable') return cur
    seen.add(cur)
    cur = s.units[cur].parentId
  }
  return id
}

/** The unit whose function made a call about `unitId`: the recorded `acting_unit_id`, or for old logs the worker itself (its own work) or the functions acting for it. */
export function actingUnitOf(s: SutraState, unitId: string, role: Role, recorded?: string | null): string {
  if (recorded) return recorded
  return role === 'leaf' ? unitId : functionsOf(s, unitId)
}

export const isViable = (s: SutraState, id: string | null | undefined) => !!id && s.units[id]?.kind === 'viable'

/**
 * The outcome chips an event leaves on roles: which unit, which role, and the short text.
 * Called by the fold after the event is applied, so names and parents are known.
 */
export function outcomesOf(e: SutraEvent, s: SutraState): { unit: string; role: Role; outcome: Outcome }[] {
  const out: { unit: string; role: Role; outcome: Outcome }[] = []
  const put = (at: string | null | undefined, role: Role, text: string, tone: Tone = 'neutral') => {
    // A worker has only its own work; anything S2–S5 did about it shows on the functions acting for it.
    const unit = at && s.units[at] && role !== 'leaf' ? functionsOf(s, at) : at
    if (unit && s.units[unit]) out.push({ unit, role, outcome: { seq: e.seq, ts: e.ts, text, tone } })
  }
  switch (e.type) {
    case 'audit_completed': {
      const r = e.result
      const { text, tone } = auditOutcome(r, r.unit_id !== e.unit_id ? `${title(s, r.unit_id)} ` : '')
      put(
        e.unit_id ?? r.unit_id,
        's3*',
        `${text}${!r.passed && r.rework_for?.length ? ' → rework' : ''}`,
        tone,
      )
      break
    }
    case 'split_proposed':
      put(e.unit_id, 's3', `proposes a split into ${e.proposal.children.length}`, 'info')
      break
    case 'split_decided': {
      const n = s.units[e.unit_id!]?.splits.at(-1)?.proposal.children.length ?? 0
      const ok = e.verdict.verdict === 'approve'
      const what = e.decided_by === e.unit_id ? `split into ${n}` : `${title(s, e.unit_id)} may split`
      put(e.decided_by, 's3', ok ? `✓ ${what}` : e.verdict.again ? `split plan of ${title(s, e.unit_id)} sent back` : `✗ split of ${title(s, e.unit_id)} refused`, ok ? 'good' : e.verdict.again ? 'warn' : 'bad')
      break
    }
    case 'split_weighed':
      put(e.decided_by, 's3', e.weighing.divide ? 'splitting is worth it' : 'one worker does it', 'info')
      break
    case 'limit_reported':
      put(e.unit_id, 'leaf', 'stuck: asks what to do', 'warn')
      break
    case 'limit_decided':
      put(s.units[e.decided_by] ? e.decided_by : e.unit_id, 's3', `${title(s, e.unit_id)}: ${REMEDY_LABEL[e.remedy].toLowerCase()}`, 'info')
      break
    case 'contract_signed': {
      const id = e.contract.unit_id || e.unit_id
      const parent = parentOf(s, id)
      const revised = isRevision(s, id, e.seq)
      put(parent ?? id, 's3', parent ? `${revised ? 'revised contract' : 'contract'} → ${title(s, id)}` : revised ? 'contract revised' : 'contract signed')
      break
    }
    case 'contract_reviewed':
      put(e.parent_unit_id, 's3', `${e.decision === 'revise' ? 'revised' : e.decision === 'guide' ? 'guided' : 'escalated'} ${title(s, e.unit_id)}`, 'info')
      break
    case 'deliverable_submitted':
      put(e.unit_id, 'leaf', '✓ submitted', 'info')
      break
    case 'rework_routed':
      put(e.from_unit_id, 's3', e.to_unit_id === e.from_unit_id ? '✗ rework' : `✗ rework → ${title(s, e.to_unit_id)}`, 'bad')
      break
    case 'integration_completed':
      put(e.unit_id, 's3', '✓ integrated', 'good')
      break
    case 'analysis_recorded':
      put(e.unit_id, 's4', `analysis: ${plural(e.analysis.activities.length, 'activity', 'activities')}`)
      break
    case 'design_proposed':
      put(e.unit_id, 's4', 'design proposed', 'info')
      break
    case 'failure_analysed':
      put(s.project.rootUnitId, 's4', 'failure analysed', 'bad')
      break
    case 'identity_proposed':
      put(e.unit_id, 's5', 'identity proposed', 'info')
      break
    case 'child_identity_written':
      put(e.written_by, 's5', `brief → ${title(s, e.unit_id)}`)
      break
    case 'follow_up_classified':
      put(s.project.rootUnitId, 's5', `follow-up: ${e.classification.kind.replace(/_/g, ' ')}`)
      break
    case 'question_answered':
      put(s.project.rootUnitId, 's5', '✓ answered you', 'good')
      break
    case 'change_routed':
      put(e.route.at_unit_id, 's5', e.route.to_existing_child ? `change → ${title(s, e.route.to_existing_child)}` : 'change routed', 'change')
      break
    case 'board_decision_posted':
      put(e.board_of, 's2', 'decision posted')
      break
    case 'conflict_raised':
      put(e.unit_id, 's2', 'conflict found', 'warn')
      break
    case 'conflict_resolved':
      put(e.unit_id, e.escalated_to_s3 ? 's3' : 's2', '✓ conflict resolved', 'good')
      break
    case 's2_message_posted':
      put(e.unit_id, 's2', `told ${plural(e.delivered_to?.length ?? 0, 'unit')}`)
      break
    case 'agent_call_finished':
      if (!e.ok) put(e.unit_id, e.role, '✗ call failed', 'bad')
      break
  }
  return out
}

// ------------------------------------------------------------------ role state

export type RoleStatus = 'idle' | 'working' | 'finished' | 'waiting'

export interface RoleView {
  role: Role
  status: RoleStatus
  /** The newest running call of this role, when working. */
  call: ActiveCall | null
  /** The last outcome, when it's recent enough to show ("just finished"). */
  outcome: Outcome | null
  /** What it waits on you for. */
  waitingFor: string | null
  /** Nothing to do here: the Coordinator of a unit with no children. */
  dormant: boolean
  failed: boolean
}

/** An outcome stays "just finished" for this many events (and, live, a few seconds: see the node). */
export const FRESH_EVENTS = 12

/** Which role an open approval waits on. Approvals carry only the unit, so this follows the kind. */
export function approvalRole(a: ApprovalModel, u: UnitModel | undefined): Role {
  if (a.kind === 'design' || a.kind === 'change_request') return 's5'
  if (a.kind === 'permission') {
    const running = Object.values(u?.activeCalls ?? {}).sort((x, y) => y.startedSeq - x.startedSeq)[0]
    return running?.role ?? 'leaf'
  }
  return 's3'
}

/** What one role of one unit is doing, from the fold alone. */
export function roleView(s: SutraState, unitId: string, role: Role): RoleView {
  const u = s.units[unitId]
  // A worker is one node: everything running for it shows there (its own work, or calls before it has
  // any functions above it), and so does anything it waits on you for.
  const whole = role === 'leaf' && !!u && u.kind !== 'viable'
  const calls = Object.values(u?.activeCalls ?? {})
    .filter((c) => whole || c.role === role)
    .sort((a, b) => b.startedSeq - a.startedSeq)
  const call = calls[0] ?? null
  const waiting = whole ? (ROLE_ORDER.map((r) => waitingOn(s, unitId, r)).find(Boolean) ?? null) : waitingOn(s, unitId, role)
  const o = u?.outcomes[role] ?? null
  const fresh = o && s.lastSeq - o.seq <= FRESH_EVENTS && (!call || call.startedSeq < o.seq) ? o : null
  const dormant = role === 's2' && !!u && u.children.length === 0
  const status: RoleStatus = waiting ? 'waiting' : call ? 'working' : fresh ? 'finished' : 'idle'
  const failed = !!u?.lastFailure && u.lastFailure.role === role && !call
  return { role, status, call, outcome: fresh, waitingFor: waiting, dormant, failed }
}

function waitingOn(s: SutraState, unitId: string, role: Role): string | null {
  const u = s.units[unitId]
  for (const id of s.approvalOrder) {
    const a = s.approvals[id]
    if (a.status !== 'pending') continue
    const at = a.unitId ?? s.project.rootUnitId
    if (at === unitId && approvalRole(a, u) === role) return a.title
  }
  if (role === 's3' && u?.held) return 'your note'
  if (
    role === 's5' &&
    unitId === s.project.rootUnitId &&
    s.project.status === 'intake' &&
    s.intake.questions.length > 0 &&
    !s.intake.answers
  )
    return 'your answers'
  return null
}

/** Open approvals anywhere in the project (the You node's badge). */
export function pendingCount(s: SutraState) {
  return s.approvalOrder.filter((id) => s.approvals[id].status === 'pending').length + Object.values(s.units).filter((u) => u.held).length
}

// ------------------------------------------------------------------ the tree

/** Root first, down to `id`. */
export function ancestry(s: SutraState, id: string): string[] {
  const out: string[] = []
  let cur: string | null = id
  while (cur && s.units[cur] && !out.includes(cur)) {
    out.unshift(cur)
    cur = s.units[cur].parentId
  }
  return out
}

/** The child of `at` whose subtree holds `x`; `at` itself when x is at; null when x is outside. */
export function branchOf(s: SutraState, at: string, x: string | null | undefined): string | null {
  let cur = x ?? null
  while (cur) {
    if (cur === at) return at
    const p: string | null = s.units[cur]?.parentId ?? null
    if (p === at) return cur
    cur = p
  }
  return null
}

// ------------------------------------------------------------------ pulses (decision 4, 20)

/**
 * Edges of a unit's diagram. Forward is the drawn direction:
 * - `you`: You → Policy (reverse: up to You);
 * - `s5-s4`, `s4-s3`: down the stack;
 * - `audit`: Manager → Auditor (reverse: the Auditor reports);
 * - `cmd`: Manager → the unit's Workers; `cmd:<child>`: Manager → a child (reverse: the child reports up);
 * - `co:<child>`: Coordinator → a child;
 * - `if:<interface>:<consumer>`: provider → consumer, through the Coordinator;
 * - `alarm`: from wherever it starts, straight up to You.
 */
export interface DiagramPulse {
  key: string
  edge: string
  reverse: boolean
  /** Short, shown on the pulse for ~2 s. */
  label: string
  /** In full, kept for the edge's hover card. */
  full: string
  tone: Tone
  delay: number
  /** A node to flash when the pulse arrives (`you`, a role, or `child:<id>`). */
  flash?: string
}

const DUR_GAP = 420

/** Which edges of `at`'s diagram an event travels, with its label. Only real events, never invented. */
export function diagramPulses(e: SutraEvent, s: SutraState, at: string): DiagramPulse[] {
  const out: DiagramPulse[] = []
  let n = 0
  const p = (edge: string, reverse: boolean, label: string, tone: Tone, full = label, extra: Partial<DiagramPulse> = {}) =>
    out.push({ key: `${e.seq}:${n++}`, edge, reverse, label: clip(label), full, tone, delay: 0, ...extra })
  const flash = (node: string, tone: Tone, label = '', full = label) =>
    out.push({ key: `${e.seq}:${n++}`, edge: '', reverse: false, label: clip(label), full, tone, delay: 0, flash: node })
  const branch = (x: string | null | undefined) => branchOf(s, at, x)
  const child = (x: string | null | undefined) => {
    const b = branch(x)
    return b && b !== at ? b : null
  }
  const direct = (x: string | null | undefined) => !!x && parentOf(s, x) === at
  const root = s.project.rootUnitId
  // A unit's own Workers edge exists only while it has no children; otherwise its Manager speaks for it.
  const own = (reverse: boolean, label: string, tone: Tone, full: string) =>
    (s.units[at]?.children.length ?? 0) === 0 ? p('cmd', reverse, label, tone, full) : flash('s3', tone, label, full)

  switch (e.type) {
    // Manager → Workers or child
    case 'contract_signed': {
      const id = e.contract.unit_id || e.unit_id
      if (direct(id)) {
        const revised = isRevision(s, id, e.seq)
        p(`cmd:${id}`, false, revised ? 'contract revised' : 'contract', 'neutral', `${revised ? 'Revised contract' : 'Contract'} for ${title(s, id)}: ${e.contract.goal}`)
      }
      break
    }
    case 'rework_routed': {
      const full = `Rework for ${title(s, e.to_unit_id)}: ${e.reason}`
      if (e.from_unit_id === at && e.to_unit_id === at) own(false, `✗ rework: ${e.reason}`, 'bad', full)
      else if (e.from_unit_id === at && direct(e.to_unit_id)) p(`cmd:${e.to_unit_id}`, false, `✗ rework: ${e.reason}`, 'bad', full)
      else if (child(e.to_unit_id)) flash(`child:${child(e.to_unit_id)}`, 'bad')
      break
    }
    case 'split_proposed': {
      const k = e.proposal.children.length
      const full = `${title(s, e.unit_id)} proposes splitting into ${k}: ${e.proposal.children.map((c) => c.title).join(', ')}. ${e.proposal.reason}`
      if (e.unit_id === at) p('s4-s3', false, `split into ${k}?`, 'info', full)
      else if (direct(e.unit_id)) p(`cmd:${e.unit_id}`, true, `asks to split into ${k}`, 'info', full)
      break
    }
    case 'split_decided': {
      const ok = e.verdict.verdict === 'approve'
      const k = s.units[e.unit_id!]?.splits.at(-1)?.proposal.children.length ?? 0
      const [no, tone] = e.verdict.again ? (['split plan sent back', 'warn'] as const) : (['✗ split refused', 'bad'] as const)
      const full = `${ok ? 'Split approved' : e.verdict.again ? 'Split plan sent back to be corrected' : 'Split refused'} for ${title(s, e.unit_id)}: ${e.verdict.reason}`
      if (e.decided_by === at && e.unit_id === at) p('s4-s3', true, ok ? `✓ split into ${k}` : no, ok ? 'good' : tone, full)
      else if (e.decided_by === at && direct(e.unit_id)) p(`cmd:${e.unit_id}`, false, ok ? '✓ split approved' : no, ok ? 'good' : tone, full)
      break
    }
    case 'split_weighed':
      if (e.unit_id === at) p('s4-s3', true, e.weighing.divide ? 'splitting is worth it' : 'one worker does it', 'info', e.weighing.reason)
      break
    case 'limit_reported':
      if (direct(e.unit_id)) p(`cmd:${e.unit_id}`, true, 'stuck: asks what to do', 'warn', `${title(s, e.unit_id)}: ${LIMIT_LABEL[e.limit.kind]}. ${e.limit.evidence}`)
      break
    case 'limit_decided':
      if (direct(e.unit_id)) p(`cmd:${e.unit_id}`, false, REMEDY_LABEL[e.remedy].toLowerCase(), 'info', `${title(s, e.unit_id)}: ${REMEDY_LABEL[e.remedy]}. ${e.reason}`)
      break
    // Child → Manager
    case 'deliverable_submitted': {
      const full = `${title(s, e.unit_id)} submitted: ${e.summary}${e.paths?.length ? ` (${e.paths.join(', ')})` : ''}`
      if (e.unit_id === at) own(true, `submitted: ${e.summary}`, 'info', full)
      else if (direct(e.unit_id)) p(`cmd:${e.unit_id}`, true, `submitted: ${e.summary}`, 'info', full)
      else if (child(e.unit_id)) flash(`child:${child(e.unit_id)}`, 'info')
      break
    }
    case 'contract_review_requested':
      if (e.parent_unit_id === at && direct(e.unit_id))
        p(`cmd:${e.unit_id}`, true, `review ${e.criterion_id || 'contract'}`, 'warn', `${title(s, e.unit_id)} asks to review ${e.criterion_id ? `criterion ${e.criterion_id}` : 'its contract'}: ${e.reason}`)
      break
    case 'contract_reviewed':
      if (e.parent_unit_id === at && direct(e.unit_id))
        p(`cmd:${e.unit_id}`, false, e.decision === 'revise' ? 'revised' : e.decision === 'guide' ? 'guided' : 'escalated', 'info', `${e.decision}: ${e.notes ?? ''}`)
      break
    // Manager ↔ Auditor
    case 'audit_completed': {
      const r = e.result
      const auditor = e.unit_id ?? r.unit_id
      const { text: label, tone } = auditOutcome(r, r.unit_id === auditor ? '' : `${title(s, r.unit_id)} `)
      const full = `${r.level} audit of ${title(s, r.unit_id)} ${r.passed ? 'passed' : onlyUnchecked(r) ? "couldn't check everything" : 'failed'} (${auditCount(r.results)}): ${r.summary}`
      if (auditor === at) p('audit', true, label, tone, full, { flash: r.unit_id === at ? 'leaf' : direct(r.unit_id) ? `child:${r.unit_id}` : undefined })
      else if (child(auditor)) flash(`child:${child(auditor)}`, tone)
      break
    }
    // Coordinator
    case 'board_decision_posted':
      if (e.board_of === at && direct(e.unit_id)) p(`co:${e.unit_id}`, true, `decision: ${e.decision.text}`, 'neutral', `${title(s, e.unit_id)} posted: ${e.decision.text}`)
      break
    case 's2_message_posted':
      if (e.unit_id === at)
        for (const id of e.delivered_to ?? []) if (direct(id)) p(`co:${id}`, false, `${e.topic}`, 'neutral', `${e.topic}: ${e.text}`)
      break
    case 'conflict_raised':
      if (e.unit_id === at)
        for (const id of e.conflict.unit_ids) if (direct(id)) p(`co:${id}`, true, `conflict: ${e.conflict.description}`, 'warn', `Conflict: ${e.conflict.description}. Proposed fix: ${e.conflict.proposed_fix}`)
      break
    case 'conflict_resolved':
      if (e.unit_id === at)
        for (const id of s.conflicts[e.conflict_id]?.conflict.unit_ids ?? [])
          if (direct(id)) p(`co:${id}`, false, `✓ ${e.resolution}`, 'good', `Resolved${e.escalated_to_s3 ? ' by the Manager' : ''}: ${e.resolution}`)
      break
    case 'interface_published': {
      const i = s.interfaces[e.interface_id]
      if (i && i.via === at)
        for (const c of i.spec.consumers ?? [])
          if (direct(c) && direct(i.spec.provider))
            p(`if:${i.spec.id}:${c}`, false, e.valid ? `${i.spec.name} ready` : `${i.spec.name} invalid`, e.valid ? 'good' : 'bad', `${i.spec.name} published${e.valid ? '' : `, with problems: ${(e.problems ?? []).join('; ')}`}`)
      break
    }
    // Policy and Strategist
    case 'child_identity_written':
      if (e.written_by === at && direct(e.unit_id)) p(`cmd:${e.unit_id}`, false, 'brief', 'neutral', `Brief for ${title(s, e.unit_id)} from the parent (S5)`)
      break
    case 'analysis_recorded':
      if (e.unit_id === at) p('s4-s3', false, `analysis: ${plural(e.analysis.activities.length, 'activity', 'activities')}`, 'neutral', `Analysis: ${e.analysis.activities.map((a) => a.name).join(', ')}${e.analysis.notes ? `. ${e.analysis.notes}` : ''}`)
      break
    case 'design_proposed':
      if (e.unit_id === at) p('s5-s4', true, 'design proposed', 'info', `Design: ${e.structure ? `${e.structure.children.length} units` : 'the root does the work itself'}`)
      break
    case 'failure_analysed':
      if (at === root) p('s4-s3', false, 'failure analysed', 'bad', e.analysis.cause)
      break
    case 'identity_proposed':
      if (e.unit_id === at) p('you', true, 'identity', 'info', e.identity.statement)
      break
    case 'follow_up_classified':
      if (at === root) p('you', false, `follow-up: ${e.classification.kind.replace(/_/g, ' ')}`, 'neutral', `${e.classification.kind}: ${e.classification.reason}`)
      break
    case 'question_answered':
      if (at === root) p('you', true, `answer: ${e.answer}`, 'good', e.answer)
      break
    case 'change_routed': {
      const r = e.route
      if (r.at_unit_id !== at) break
      if (r.to_existing_child && direct(r.to_existing_child)) p(`cmd:${r.to_existing_child}`, false, `change: ${r.reason}`, 'change', `Change for ${title(s, r.to_existing_child)}: ${r.reason}`)
      else p('s5-s4', false, `change: ${r.reason}`, 'change', r.reason)
      break
    }
    // You
    case 'intake_questions_asked':
      if (at === root) p('you', true, `${plural(e.questions.questions.length, 'question')} for you`, 'warn', e.questions.questions.map((q) => q.question).join(' · '))
      break
    case 'intake_answered':
      if (at === root) p('you', false, 'your answers', 'neutral', e.answers.join(' · '))
      break
    case 'approval_requested':
    case 'approval_resolved': {
      const a = e.type === 'approval_requested' ? null : s.approvals[e.approval_id]
      const unit = (e.type === 'approval_requested' ? e.unit_id : a?.unitId) ?? root
      const name = e.type === 'approval_requested' ? e.title : (a?.title ?? 'approval')
      const inside = !!branch(unit)
      if (e.type === 'approval_requested') {
        if (inside) p('you', true, `approval: ${name}`, 'warn', `${title(s, unit)} asks you: ${name}${e.detail ? `. ${e.detail}` : ''}`, { flash: 'you' })
        else flash('you', 'warn', `approval: ${name}`)
      } else {
        const label = e.approved ? `✓ ${e.choice || 'approved'}` : `✗ ${e.choice || 'denied'}`
        if (inside) p('you', false, label, e.approved ? 'good' : 'bad', `You ${e.approved ? 'approved' : 'refused'} "${name}"${e.note ? `: ${e.note}` : ''}`)
      }
      break
    }
    // The alarm line: from any depth straight to You.
    case 'algedonic_signal_raised':
    case 'policy_violation_blocked': {
      const label = e.type === 'algedonic_signal_raised' ? `alarm: ${e.detail || e.trigger.replace(/_/g, ' ')}` : `blocked: ${e.tool_name}`
      const full = e.type === 'algedonic_signal_raised' ? `Alarm from ${title(s, e.unit_id ?? root)} (${e.trigger.replace(/_/g, ' ')}): ${e.detail}` : `Blocked ${e.tool_name} in ${title(s, e.unit_id ?? root)}: ${e.detail}`
      const from = branch(e.unit_id ?? root)
      if (from) {
        const src = from === at ? (e.type === 'policy_violation_blocked' ? 'leaf' : 's3') : `child:${from}`
        flash(src, 'signal')
        p('alarm', false, label, 'signal', full, { flash: 'you', delay: 120 })
      } else flash('you', 'signal', label, full)
      break
    }
  }
  // A worker's diagram is only the worker (and You): what would travel its functions' edges lands on it.
  if (s.units[at] && s.units[at].kind !== 'viable')
    for (const x of out) {
      if (x.edge && x.edge !== 'you') {
        x.edge = ''
        x.flash = 'leaf'
      } else if (x.flash && x.flash !== 'you') x.flash = 'leaf'
    }
  // Space out several pulses from one event so they read one after another.
  let d = 0
  for (const x of out) {
    if (x.edge) {
      x.delay += d
      d += DUR_GAP / 4
    }
  }
  return out
}

/** The recent messages on each edge of `at`'s diagram, newest first (the edge's hover card). */
export function edgeHistory(events: readonly SutraEvent[], s: SutraState, at: string, perEdge = 6, scan = 600) {
  const out: Record<string, { seq: number; ts: string; text: string; tone: Tone }[]> = {}
  const end = Math.min(events.length, s.count)
  for (let i = end - 1; i >= Math.max(0, end - scan); i--) {
    const e = events[i]
    for (const x of diagramPulses(e, s, at)) {
      if (!x.edge) continue
      const list = (out[x.edge] ??= [])
      if (list.length < perEdge) list.push({ seq: e.seq, ts: e.ts, text: x.full, tone: x.tone })
    }
  }
  return out
}

// ------------------------------------------------------------------ the role panel (14)

export interface RoleCall {
  callId: string
  purpose: string
  model: string
  startedSeq: number
  startedTs: string
  finished: { seq: number; ts: string; ok: boolean; error: string; turns: number; costUsd: number; durationMs: number } | null
  /** Events this unit produced while the call ran (the call's own bookkeeping left out). */
  produced: SutraEvent[]
}

const BOOKKEEPING = new Set(['agent_call_started', 'agent_call_finished', 'budget_consumed'])

/**
 * One role's calls in one unit, newest first, from the event log. Stage d swaps in the server's
 * call records (steps, transcript, instructions, message); until then this is what the log knows.
 */
export function callsOf(events: readonly SutraEvent[], count: number, unitId: string, role: Role): RoleCall[] {
  const calls: RoleCall[] = []
  const open = new Map<string, RoleCall>()
  for (let i = 0; i < Math.min(count, events.length); i++) {
    const e = events[i]
    if (e.unit_id !== unitId) continue
    if (e.type === 'agent_call_started' && e.role === role) {
      const c: RoleCall = { callId: e.call_id, purpose: e.purpose, model: e.model, startedSeq: e.seq, startedTs: e.ts, finished: null, produced: [] }
      calls.push(c)
      open.set(e.call_id, c)
    } else if (e.type === 'agent_call_finished' && open.has(e.call_id)) {
      open.get(e.call_id)!.finished = { seq: e.seq, ts: e.ts, ok: e.ok, error: e.error ?? '', turns: e.turns ?? 0, costUsd: e.cost_usd ?? 0, durationMs: e.duration_ms ?? 0 }
      open.delete(e.call_id)
    } else if (!BOOKKEEPING.has(e.type)) {
      for (const c of open.values()) c.produced.push(e)
      // What a call leads to lands just after it finishes (a submission, an audit result).
      const last = calls.at(-1)
      if (last?.finished && !open.size && e.seq - last.finished.seq <= 3) last.produced.push(e)
    }
  }
  return calls.reverse()
}
