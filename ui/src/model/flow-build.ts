// A client-side stand-in for the engine's step builder (sutra/observer/steps.py, docs/observer.md
// "Steps"), so the mock source can serve Flow before the engine does. Pure: events + state in, Flow out.
import type { Role } from '@/contracts/types'
import type { SutraEvent } from '@/model/events'
import type { SutraState } from '@/model/state'
import { onlyUnchecked } from '@/lib/short'
import { describe } from '@/model/labels'
import { ROLE_INFO } from '@/model/vsm'
import type { FlowData, FlowLane, FlowLink, FlowStep } from '@/source/types'

type E = SutraEvent & Record<string, unknown>
const SYSTEM_ROLES: Role[] = ['s5', 's4', 's3', 's3*', 's2']
const S2_TYPES = new Set(['unit_blocked', 'unit_unblocked', 'interface_published', 'interface_registered', 'conflict_raised', 'conflict_resolved', 'board_decision_posted', 's2_message_posted'])
const YOU_TYPES = new Set(['follow_up_received', 'intake_answered', 'design_decided', 'change_request_queued', 'change_request_started', 'change_request_completed', 'approval_requested', 'approval_resolved', 'algedonic_signal_raised', 'project_status_changed', 'project_created'])
const CODE_TYPES = new Set([
  ...S2_TYPES,
  ...YOU_TYPES,
  'unit_state_changed',
  'reserve_drawn',
  'budget_topped_up',
  'driver_failed',
  'driver_retried',
  'rate_limit_paused',
  'rate_limit_resumed',
  'policy_violation_blocked',
  'rework_routed',
  'audit_completed',
  'split_decided',
  'split_weighed',
  'limit_reported',
  'limit_decided',
])

const KEY_TYPES = new Set(['split_decided', 'split_weighed', 'limit_reported', 'limit_decided', 'audit_completed'])

function trouble(e: E): 'red' | 'amber' | null {
  switch (e.type) {
    case 'algedonic_signal_raised':
    case 'driver_failed':
    case 'policy_violation_blocked':
      return 'red'
    case 'audit_completed':
      return e.result.passed ? null : onlyUnchecked(e.result) ? 'amber' : 'red'
    case 'project_status_changed':
      return e.status === 'failed' ? 'red' : null
    case 'rework_routed':
    case 'driver_retried':
    case 'rate_limit_paused':
    case 'approval_requested':
      return 'amber'
  }
  return null
}

const worst = (a: 'red' | 'amber' | null, b: 'red' | 'amber' | null) => (a === 'red' || b === 'red' ? 'red' : a ?? b)

export function buildFlow(events: readonly SutraEvent[], s: SutraState, levelIn: string | null): FlowData {
  const root = s.project.rootUnitId ?? ''
  const level = levelIn && s.units[levelIn] ? levelIn : root
  const L = s.units[level]
  const children = L?.children ?? []
  const lanes: FlowLane[] = [{ lane_id: 'you', kind: 'you', title: 'You', card: { stats: {} } }]
  for (const r of SYSTEM_ROLES) lanes.push({ lane_id: r, kind: 'system', role: r, unit_id: level, title: ROLE_INFO[r].name, card: { stats: {} } })
  if (children.length) for (const c of children) lanes.push({ lane_id: `unit:${c}`, kind: 'unit', unit_id: c, title: s.units[c]?.title ?? c, card: { stats: {} } })
  else lanes.push({ lane_id: 'work', kind: 'work', unit_id: level, title: 'Work', card: { stats: {} } })

  /** The child of `level` whose subtree holds `uid`; `level` itself; or null when outside the level. */
  const branch = (uid: string | null | undefined): string | null => {
    if (!uid) return null
    let cur: string | null = uid
    while (cur) {
      if (cur === level) return level
      const parent: string | null = s.units[cur]?.parentId ?? null
      if (parent === level) return cur
      cur = parent
    }
    return null
  }

  const steps: FlowStep[] = []
  const open = new Map<string, FlowStep>()
  const inCall = new Map<string, FlowStep>() // unit id -> its running call step
  const byEvent = new Map<number, FlowStep>()
  const list = events as readonly E[]

  for (const e of list) {
    const uid = (e.unit_id as string | null) ?? null
    const b = branch(uid)
    const atRoot = level === root
    if (e.type === 'agent_call_started') {
      if (!b) continue
      const role = e.role as Role
      const lane = b !== level ? `unit:${b}` : role === 'leaf' ? 'work' : role
      const st: FlowStep = {
        step_id: `call:${e.call_id}`,
        lane_id: lane,
        kind: 'call',
        call_id: e.call_id as string,
        role,
        unit_id: uid,
        seq_from: e.seq,
        seq_to: e.seq,
        ts_start: e.ts,
        ts_end: null,
        title: `${role === 'leaf' ? 'Worker' : ROLE_INFO[role]?.code ?? role} · ${(e.purpose as string) || 'call'}`,
        caption: null,
        importance: 'key',
        trouble: null,
        is_split: false,
        event_seqs: [e.seq],
      }
      steps.push(st)
      open.set(e.call_id as string, st)
      if (uid) inCall.set(uid, st)
      byEvent.set(e.seq, st)
      continue
    }
    if (e.type === 'agent_call_finished') {
      const st = open.get(e.call_id as string)
      if (!st) continue
      st.seq_to = e.seq
      st.ts_end = e.ts
      st.event_seqs.push(e.seq)
      if (e.ok === false) st.trouble = 'red'
      open.delete(e.call_id as string)
      if (uid && inCall.get(uid) === st) inCall.delete(uid)
      byEvent.set(e.seq, st)
      continue
    }
    if (e.type === 'role_split') {
      const st = steps.find((x) => x.call_id === e.call_id)
      if (!st) continue
      st.is_split = true
      st.event_seqs.push(e.seq)
      byEvent.set(e.seq, st)
      continue
    }
    const running = uid ? inCall.get(uid) : undefined
    if (running && b) {
      // Inside a call's window: the event belongs to the call step.
      running.event_seqs.push(e.seq)
      running.trouble = worst(running.trouble, trouble(e))
      if (e.type === 'split_proposed' || e.type === 'split_decided') running.is_split = true
      byEvent.set(e.seq, running)
      if (!CODE_TYPES.has(e.type) || !trouble(e)) continue
    }
    if (!CODE_TYPES.has(e.type)) continue
    let lane: string | null = null
    if (YOU_TYPES.has(e.type)) lane = b || (atRoot && !uid) ? 'you' : null
    else if (!b) lane = null
    else if (b !== level) lane = `unit:${b}`
    else if (S2_TYPES.has(e.type)) lane = 's2'
    else if (e.type === 'audit_completed') lane = 's3*'
    else if (e.type === 'split_decided' || e.type === 'split_weighed') lane = 's3'
    else lane = children.length ? 's3' : 'work'
    if (!lane) continue
    const t = trouble(e)
    const prev = steps[steps.length - 1]
    // A burst of state changes on one unit is one step.
    if (e.type === 'unit_state_changed' && prev?.kind === 'code' && prev.lane_id === lane && prev.title.startsWith('State') && prev.unit_id === uid) {
      prev.event_seqs.push(e.seq)
      prev.seq_to = e.seq
      byEvent.set(e.seq, prev)
      continue
    }
    const d = describe(e, s)
    const st: FlowStep = {
      step_id: `ev:${e.seq}`,
      lane_id: lane,
      kind: 'code',
      role: null,
      unit_id: uid,
      seq_from: e.seq,
      seq_to: e.seq,
      ts_start: e.ts,
      ts_end: null,
      title: e.type === 'unit_state_changed' ? `State: ${d.text}` : d.text,
      caption: null,
      importance: t || YOU_TYPES.has(e.type) || KEY_TYPES.has(e.type) ? 'key' : 'detail',
      trouble: t,
      is_split: e.type === 'split_decided',
      event_seqs: [e.seq],
    }
    steps.push(st)
    byEvent.set(e.seq, st)
  }

  // Links the log proves (docs/observer.md "Links"), between distinct steps at this level.
  const links: FlowLink[] = []
  const link = (a: FlowStep | undefined, b: FlowStep | undefined, kind: string) => {
    if (a && b && a !== b && !links.some((l) => l.from_step === a.step_id && l.to_step === b.step_id)) links.push({ from_step: a.step_id, to_step: b.step_id, kind })
  }
  const firstAfter = (seq: number, pred: (st: FlowStep) => boolean) => steps.find((st) => st.seq_from > seq && pred(st))
  const approvalReq = new Map<string, FlowStep>()
  const published = new Map<string, FlowStep>()
  for (const e of list) {
    const st = byEvent.get(e.seq)
    if (!st) continue
    if (e.type === 'rework_routed') {
      const to = branch(e.to_unit_id as string)
      link(st, firstAfter(e.seq, (x) => x.unit_id === e.to_unit_id || (to !== level && x.lane_id === `unit:${to}`)), 'rework')
    } else if (e.type === 'approval_requested') approvalReq.set(e.approval_id as string, st)
    else if (e.type === 'approval_resolved') link(approvalReq.get(e.approval_id as string), st, 'approval')
    else if (e.type === 'interface_published') published.set(e.interface_id as string, st)
    else if (e.type === 'unit_unblocked') for (const p of published.values()) link(p, st, 'interface')
    else if (e.type === 'contract_signed') {
      const child = e.unit_id as string
      link(st, firstAfter(e.seq, (x) => x.kind === 'call' && x.unit_id === child), 'contract')
    } else if (e.type === 'split_proposed') link(st, firstAfter(e.seq, (x) => x.is_split && x !== st), 'split')
  }

  // Captions: the mock "observer" captions every finished call with its most telling event.
  for (const st of steps) {
    if (st.kind !== 'call' || !st.ts_end) continue
    const told = st.event_seqs
      .map((q) => list.find((e) => e.seq === q))
      .filter((e): e is E => !!e && e.type !== 'agent_call_started' && e.type !== 'agent_call_finished' && e.type !== 'budget_consumed' && e.type !== 'check_recorded')
      .map((e) => describe(e, s))
      .filter((d) => !d.quiet)
    // Mock calls rarely hold events of their own: take what the call led to (the next telling event).
    if (!told.length) {
      const i = list.findIndex((e) => e.seq === st.seq_to)
      for (const e of list.slice(i + 1, i + 6)) {
        if (e.type === 'agent_call_started') break
        const d = describe(e, s)
        if (!d.quiet && e.type !== 'budget_consumed' && e.type !== 'check_recorded') {
          told.push(d)
          break
        }
      }
    }
    if (told.length) st.caption = told[told.length - 1].text.slice(0, 140)
    if (!told.length && st.role === 'leaf') st.importance = 'detail'
  }

  // Lane cards: stats from events (+ a run-specific line).
  for (const ln of lanes) {
    const mine = steps.filter((x) => x.lane_id === ln.lane_id)
    const calls = mine.filter((x) => x.kind === 'call')
    const cost = calls.reduce((n, x) => n + Number((list.find((e) => e.seq === x.seq_to && e.type === 'agent_call_finished')?.cost_usd as number) ?? 0), 0)
    const u = ln.kind === 'unit' || ln.kind === 'work' ? s.units[ln.unit_id ?? ''] : null
    if (u) {
      const passed = u.audits.filter((a) => a.result.passed).length
      ln.card.stats = { files: u.submissions.at(-1)?.paths.length ?? 0, cost: +cost.toFixed(2), turns: calls.length, audits_passed: passed, audits_failed: u.audits.length - passed, rework: u.reworkCount }
      ln.card.line = `${u.title}: ${u.submissions.length ? `delivered ${u.submissions.at(-1)?.paths.length ?? 0} file(s)` : 'nothing delivered yet'}${u.reworkCount ? ` after ${u.reworkCount} rework` : ''}; ${passed}/${u.audits.length} audits passed.`
    } else if (ln.kind === 'system') {
      ln.card.stats = { calls: calls.length, cost: +cost.toFixed(2), decisions: mine.filter((x) => x.importance === 'key').length }
      if (calls.length) ln.card.line = `${calls.length} call${calls.length === 1 ? "" : "s"}; last: ${calls.at(-1)?.caption ?? calls.at(-1)?.title}`
    } else if (ln.kind === 'you') {
      ln.card.stats = { messages: mine.length }
      ln.card.line = mine.length ? `${mine.filter((x) => x.trouble === 'amber').length} approval(s) asked of you` : null
    }
  }

  const captioned = steps.filter((x) => x.caption).length
  return {
    level_unit_id: level,
    lanes,
    steps,
    links,
    meter: { spent_usd: +(captioned * 0.004).toFixed(3), cap_usd: 1, capped: false },
    captioned_through_seq: list.at(-1)?.seq ?? 0,
    last_seq: list.at(-1)?.seq ?? 0,
  }
}
