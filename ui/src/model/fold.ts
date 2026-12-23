import type { Policy } from '@/contracts/types'
import type { SutraEvent } from './events'
import { actingUnitOf, outcomesOf } from './vsm'
import { type Bundle, type SentFile, type SutraState, type UnitModel, ZERO, emptyState } from './state'

const add = (a: Bundle, b: Bundle): Bundle => ({
  cost_usd: a.cost_usd + b.cost_usd,
  turns: a.turns + b.turns,
  seconds: a.seconds + b.seconds,
})

/** Never below zero, like the server's BudgetBundle. */
const sub = (a: Bundle, b: Bundle): Bundle => ({
  cost_usd: Math.max(0, a.cost_usd - b.cost_usd),
  turns: Math.max(0, a.turns - b.turns),
  seconds: Math.max(0, a.seconds - b.seconds),
})

/** Count a call's cost and turns, and its time only where no other call in `u`'s tree was already running. */
function spendInTree(u: UnitModel, amount: Bundle, ts: string) {
  let end = Date.parse(ts) / 1000
  let start = end - amount.seconds
  const apart = u.budget.busy.filter(([a, b]) => b < start || a > end)
  for (const [a, b] of u.budget.busy) {
    if (b < start || a > end) continue
    start = Math.min(start, a)
    end = Math.max(end, b)
  }
  u.budget.busy = [...apart, [start, end]]
  u.budget.treeSpent = { ...add(u.budget.treeSpent, amount), seconds: Math.round(u.budget.busy.reduce((n, [a, b]) => n + b - a, 0)) }
}

const BUDGET_MOVES = new Set<string>(['budget_allocated', 'budget_consumed', 'budget_returned', 'reserve_drawn', 'budget_topped_up'])

/** Money or turns a unit has left for its own work; negative when it overspent. */
export const leftOf = (b: UnitModel['budget'], dim: 'cost_usd' | 'turns') => b.allocated[dim] - b.delegated[dim] - b.spent[dim] - b.absorbed[dim]

/**
 * What others overspent, taken from the parent and up; what the unit without a parent can't cover comes from
 * the units that still have something, in proportion. The same rules as `_settle` in sutra/core/accounts.py.
 */
function settle(s: SutraState) {
  const units = s.unitOrder.map((id) => s.units[id]).reverse() // children first
  for (const u of units) u.budget.absorbed = { ...ZERO }
  for (const dim of ['cost_usd', 'turns'] as const) {
    let over = 0
    for (const u of units) {
      const left = leftOf(u.budget, dim)
      if (left >= -1e-9) continue
      const parent = u.parentId ? s.units[u.parentId] : null
      if (parent) parent.budget.absorbed[dim] -= left
      else if (u.budget.allocated[dim] > 0) over -= left
    }
    const having = units.filter((u) => leftOf(u.budget, dim) > 0)
    const have = having.reduce((n, u) => n + leftOf(u.budget, dim), 0)
    over = Math.min(over, have)
    let run = 0
    let given = 0
    for (const u of having) {
      run += leftOf(u.budget, dim)
      const upto = dim === 'turns' ? Math.floor((over * run) / have) : (over * run) / have
      u.budget.absorbed[dim] += upto - given
      given = upto
    }
  }
}

const EMPTY_POLICY: Policy = { kind: 'child_identity' }

function newUnit(id: string, seq: number, ts: string): UnitModel {
  return {
    id,
    parentId: null,
    depth: 0,
    title: id,
    path: '',
    kind: 'leaf',
    viableSeq: null,
    state: 'working',
    checks: {},
    policy: EMPTY_POLICY,
    contract: null,
    contractVersions: [],
    contractReviews: [],
    held: null,
    analysis: null,
    createdSeq: seq,
    createdTs: ts,
    children: [],
    budget: {
      allocated: { ...ZERO },
      own: null,
      reserve: null,
      delegated: { ...ZERO },
      spent: { ...ZERO },
      treeSpent: { ...ZERO },
      absorbed: { ...ZERO },
      busy: [],
    },
    estimates: [],
    request: null,
    limitReports: [],
    activeCalls: {},
    lastFailure: null,
    driverFailures: [],
    lastActive: {},
    outcomes: {},
    callCount: 0,
    blockedOn: null,
    paused: false,
    cancelled: false,
    failed: false,
    progress: [],
    submissions: [],
    audits: [],
    failedAuditStreak: 0,
    reworkCount: 0,
    splits: [],
    integrations: [],
    eventSeqs: [],
    lastStateReason: '',
  }
}

/** Get a unit, creating a placeholder if an event names a unit before its unit_created. */
function unit(s: SutraState, id: string, e: SutraEvent): UnitModel {
  let u = s.units[id]
  if (!u) {
    u = newUnit(id, e.seq, e.ts)
    s.units[id] = u
    s.unitOrder.push(id)
  }
  return u
}

/** The worker reported a limit and nobody has decided yet. */
export const awaitsDecision = (u: UnitModel) => u.state === 'working' && u.limitReports.some((r) => !r.decision)

function touch(s: SutraState, id: string | null | undefined, e: SutraEvent) {
  if (!id) return
  const u = unit(s, id, e)
  if (u.eventSeqs[u.eventSeqs.length - 1] !== e.seq) u.eventSeqs.push(e.seq)
}

function ancestors(s: SutraState, id: string): string[] {
  const out: string[] = []
  let cur = s.units[id]?.parentId ?? null
  while (cur) {
    out.push(cur)
    cur = s.units[cur]?.parentId ?? null
  }
  return out
}

/**
 * Apply one event to the state, in place. Callers own the state object; use
 * `foldEvents` or the `Replayer` for an immutable view.
 */
export function applyEvent(s: SutraState, e: SutraEvent): SutraState {
  s.count += 1
  s.lastSeq = e.seq
  s.lastTs = e.ts
  if (!s.project.id) s.project.id = e.project_id
  touch(s, e.unit_id, e)

  // Not in the generated contracts yet (docs/attachments.md): read loosely.
  if ((e as { type: string }).type === 'attachments_added') {
    const x = e as unknown as { message_ref?: string; files?: Partial<SentFile>[] }
    s.attachments.push({
      seq: e.seq,
      ts: e.ts,
      messageRef: String(x.message_ref ?? ''),
      files: (x.files ?? []).map((f) => ({ path: f.path ?? '', name: f.name ?? (f.path ?? '').split('/').pop() ?? '', kind: f.kind ?? 'text', converted: f.converted ?? [], annotated_of: f.annotated_of ?? null, note: f.note ?? '' })),
    })
  }

  switch (e.type) {
    // ------------------------------------------------------------ project lifecycle
    case 'project_created':
      Object.assign(s.project, {
        name: e.name,
        goal: e.goal,
        workspace: e.workspace,
        budget: e.budget,
        goalBrief: e.goal_brief,
        organisationPolicy: e.organisation_policy,
        createdTs: e.ts,
      })
      break
    case 'project_status_changed':
      s.project.status = e.status
      s.project.statusReason = e.reason ?? ''
      if (e.status !== 'failed') {
        // It goes on: how the earlier run ended no longer says anything.
        s.failure = null
        s.unfinished = ''
      }
      if (e.status === 'running' || e.status === 'ready') reopen(s) // reopened after a cancellation
      break
    case 'project_paused':
      if (e.unit_id) {
        for (const id of subtree(s, e.unit_id)) s.units[id].paused = true
      } else s.project.paused = true
      break
    case 'project_resumed':
      if (e.unit_id) {
        for (const id of subtree(s, e.unit_id)) s.units[id].paused = false
      } else {
        s.project.paused = false
        for (const u of Object.values(s.units)) u.paused = false
      }
      break
    case 'project_cancelled':
      if (e.unit_id) {
        for (const id of subtree(s, e.unit_id)) {
          s.units[id].cancelled = true
          s.units[id].activeCalls = {}
        }
      } else {
        s.project.cancelled = true
        for (const u of Object.values(s.units)) u.activeCalls = {}
      }
      break

    // ------------------------------------------------------------ intake
    case 'intake_questions_asked':
      s.intake.questions = e.questions.questions ?? []
      s.intake.questionsSeq = e.seq
      break
    case 'intake_answered':
      s.intake.answers = e.answers
      s.intake.notes = String((e as { notes?: string }).notes ?? '')
      break
    case 'identity_proposed':
      s.intake.identity = e.identity
      s.intake.identitySeq = e.seq
      break
    case 'design_proposed':
      s.intake.analysis = e.analysis
      s.intake.contract = e.contract
      s.intake.structure = e.structure ?? null
      s.intake.plan = e.plan ?? null
      s.intake.designSeq = e.seq
      s.intake.warnings = (e as { warnings?: unknown }).warnings ?? null
      break
    case 'design_decided':
      s.intake.decision = { approved: e.approved, editNotes: e.edit_notes ?? '', seq: e.seq }
      if (!e.approved && e.edit_notes) {
        // A redesign was requested: the next design_proposed replaces this one.
        s.intake.designSeq = null
        s.intake.weighing = null
      }
      break

    // ------------------------------------------------------------ organisation
    case 'unit_created': {
      const u = unit(s, e.unit_id!, e)
      Object.assign(u, {
        parentId: e.parent_id ?? null,
        depth: e.depth,
        title: e.title,
        path: e.path,
        policy: e.policy,
        createdSeq: e.seq,
        createdTs: e.ts,
      })
      if (u.parentId) {
        const p = unit(s, u.parentId, e)
        if (!p.children.includes(u.id)) p.children.push(u.id)
      } else if (!s.project.rootUnitId) s.project.rootUnitId = u.id
      break
    }
    case 'child_identity_written': {
      unit(s, e.unit_id!, e).policy = e.policy
      markActive(s, e.written_by, 's5', e.seq)
      touch(s, e.written_by, e)
      break
    }
    case 'unit_kind_changed': {
      const u = unit(s, e.unit_id!, e)
      if (e.kind === 'viable' && u.kind !== 'viable') u.viableSeq = e.seq
      if (e.kind !== 'viable') u.viableSeq = null
      u.kind = e.kind
      break
    }
    case 'contract_signed': {
      const id = e.contract.unit_id || e.unit_id!
      const u = unit(s, id, e)
      u.contract = e.contract
      u.contractVersions.push({ seq: e.seq, ts: e.ts, contract: e.contract })
      touch(s, id, e)
      if (e.unit_id) markActive(s, s.units[id].parentId ?? id, 's3', e.seq)
      break
    }
    case 'unit_held': {
      unit(s, e.unit_id!, e).held = { seq: e.seq, ts: e.ts, reason: e.reason }
      touch(s, e.unit_id, e)
      break
    }
    case 'unit_released': {
      unit(s, e.unit_id!, e).held = null
      touch(s, e.unit_id, e)
      break
    }
    case 'contract_review_requested': {
      const u = unit(s, e.unit_id!, e)
      u.contractReviews.push({
        seq: e.seq,
        ts: e.ts,
        parentId: e.parent_unit_id,
        criterionId: e.criterion_id || null,
        trigger: e.trigger,
        reason: e.reason,
        outcome: null,
      })
      touch(s, e.unit_id, e)
      touch(s, e.parent_unit_id, e)
      markActive(s, e.parent_unit_id, 's3', e.seq)
      break
    }
    case 'contract_reviewed': {
      const u = unit(s, e.unit_id!, e)
      const review = u.contractReviews.find((r) => r.seq === e.request_seq)
      if (review) review.outcome = { seq: e.seq, ts: e.ts, decision: e.decision, notes: e.notes ?? '' }
      touch(s, e.unit_id, e)
      touch(s, e.parent_unit_id, e)
      markActive(s, e.parent_unit_id, 's3', e.seq)
      break
    }
    case 'analysis_recorded': {
      const u = unit(s, e.unit_id!, e)
      u.analysis = e.analysis
      if (u.id === s.project.rootUnitId && !s.intake.analysis) s.intake.analysis = e.analysis
      markActive(s, u.id, 's4', e.seq)
      break
    }
    case 'split_proposed':
      unit(s, e.unit_id!, e).splits.push({ seq: e.seq, proposal: e.proposal, midWork: e.mid_work ?? false })
      break
    case 'split_decided': {
      const u = unit(s, e.unit_id!, e)
      const last = u.splits[u.splits.length - 1]
      if (last) {
        last.verdict = e.verdict
        last.decidedBy = e.decided_by
      }
      markActive(s, e.decided_by, 's3', e.seq)
      touch(s, e.decided_by, e)
      break
    }
    case 'split_weighed': {
      // The first structure is weighed at intake, before any split event.
      const last = unit(s, e.unit_id!, e).splits.at(-1)
      if (last) {
        last.weighing = e.weighing
        if (e.limit) last.proposal = { ...last.proposal, limit: e.limit } // the plan may name none, or one that a split can't solve
      } else s.intake.weighing = e.weighing
      markActive(s, e.decided_by, 's3', e.seq)
      touch(s, e.decided_by, e)
      break
    }
    case 'limit_reported':
      unit(s, e.unit_id!, e).limitReports.push({ event: e, decision: null })
      break
    case 'limit_decided': {
      const r = unit(s, e.unit_id!, e).limitReports.find((x) => x.event.report_id === e.report_id)
      if (r) r.decision = e
      if (s.units[e.decided_by]) {
        markActive(s, e.decided_by, 's3', e.seq)
        touch(s, e.decided_by, e)
      }
      break
    }
    case 'unit_state_changed': {
      const u = unit(s, e.unit_id!, e)
      u.state = e.state
      u.lastStateReason = e.reason ?? ''
      if (e.state === 'working' && e.reason) {
        // Rework or a change request reopens the unit: its checks start again.
        u.checks = {}
      } else if (['delivered', 'accepted', 'final'].includes(e.state)) u.driverFailures = [] // the work got done without the failed turn
      break
    }
    case 'check_recorded':
      unit(s, e.unit_id!, e).checks[e.level] = e.passed
      break

    // ------------------------------------------------------------ coordination (S2)
    case 'interface_registered': {
      const via = e.unit_id ?? s.units[e.interface.provider]?.parentId ?? ''
      s.interfaces[e.interface.id] = { spec: e.interface, via, registeredSeq: e.seq, published: null }
      touch(s, e.interface.provider, e)
      for (const c of e.interface.consumers ?? []) touch(s, c, e)
      markActive(s, via, 's2', e.seq)
      break
    }
    case 'interface_published': {
      const i = s.interfaces[e.interface_id]
      if (i) {
        i.published = { seq: e.seq, valid: e.valid, problems: e.problems ?? [], path: e.path }
        markActive(s, i.via, 's2', e.seq)
        for (const c of i.spec.consumers ?? []) touch(s, c, e)
      }
      break
    }
    case 'unit_blocked': {
      const u = unit(s, e.unit_id!, e)
      u.blockedOn = e.waiting_for
      if (u.parentId) markActive(s, u.parentId, 's2', e.seq)
      break
    }
    case 'unit_unblocked': {
      const u = unit(s, e.unit_id!, e)
      u.blockedOn = null
      if (u.parentId) markActive(s, u.parentId, 's2', e.seq)
      break
    }
    case 'board_decision_posted':
      ;(s.boards[e.board_of] ??= []).push({ seq: e.seq, decision: e.decision, supersededSeq: null })
      markActive(s, e.board_of, 's2', e.seq)
      touch(s, e.board_of, e)
      break
    case 's2_message_posted':
      s.s2Messages.push({
        seq: e.seq,
        at: e.unit_id,
        topic: e.topic,
        text: e.text,
        deliveredTo: e.delivered_to ?? [],
      })
      if (e.unit_id) markActive(s, e.unit_id, 's2', e.seq)
      for (const d of e.delivered_to ?? []) touch(s, d, e)
      break
    case 'conflict_raised':
      s.conflicts[e.conflict.id] = {
        conflict: e.conflict,
        at: e.unit_id ?? '',
        detectedBy: e.detected_by,
        raisedSeq: e.seq,
        resolution: null,
      }
      if (e.unit_id) markActive(s, e.unit_id, 's2', e.seq)
      for (const id of e.conflict.unit_ids) touch(s, id, e)
      break
    case 'conflict_resolved': {
      const c = s.conflicts[e.conflict_id]
      if (c) {
        c.resolution = { seq: e.seq, text: e.resolution, escalatedToS3: e.escalated_to_s3 ?? false }
        const replaced = new Set(e.replaces ?? [])
        for (const entry of s.boards[c.at] ?? []) if (replaced.has(entry.decision.id)) entry.supersededSeq = e.seq
        markActive(s, c.at, e.escalated_to_s3 ? 's3' : 's2', e.seq)
      }
      break
    }

    // ------------------------------------------------------------ work and audit
    case 'progress_reported':
      unit(s, e.unit_id!, e).progress.push({ seq: e.seq, ts: e.ts, text: e.text })
      break
    case 'deliverable_submitted':
      unit(s, e.unit_id!, e).submissions.push({ seq: e.seq, ts: e.ts, summary: e.summary, paths: e.paths ?? [] })
      break
    case 'audit_completed': {
      const auditor = e.unit_id ?? e.result.unit_id
      const record = { seq: e.seq, ts: e.ts, auditor, result: e.result, repeated: e.repeated ?? false }
      const subject = unit(s, e.result.unit_id, e)
      subject.audits.push(record)
      // The same failure repeated for identical work isn't another one.
      if (!e.repeated) subject.failedAuditStreak = e.result.passed ? 0 : subject.failedAuditStreak + 1
      // Children named for rework also get the audit in their record.
      for (const c of e.result.rework_for ?? []) {
        if (c !== subject.id) {
          const cu = unit(s, c, e)
          cu.audits.push(record)
          if (!e.repeated) cu.failedAuditStreak += 1
          touch(s, c, e)
        }
      }
      markActive(s, auditor, 's3*', e.seq)
      break
    }
    case 'rework_routed':
      s.rework.push({ seq: e.seq, from: e.from_unit_id, to: e.to_unit_id, reason: e.reason })
      unit(s, e.to_unit_id, e).reworkCount += 1
      touch(s, e.to_unit_id, e)
      markActive(s, e.from_unit_id, 's3', e.seq)
      break
    case 'integration_completed': {
      const u = unit(s, e.unit_id!, e)
      u.integrations.push({ seq: e.seq, summary: e.summary })
      markActive(s, u.id, 's3', e.seq)
      break
    }

    // ------------------------------------------------------------ budget
    case 'estimate_recorded': {
      const u = unit(s, e.unit_id!, e)
      u.estimates.push({ seq: e.seq, estimate: e.estimate, ownWork: !!e.own_work, spentBefore: u.budget.spent })
      break
    }
    case 'budget_planned': {
      const u = unit(s, e.unit_id!, e)
      u.budget.own = e.own
      u.budget.reserve = e.pot
      for (const x of e.units) touch(s, x.unit_id, e)
      break
    }
    case 'budget_allocated': {
      const u = unit(s, e.unit_id!, e)
      u.budget.allocated = add(u.budget.allocated, e.amount)
      u.budget.reserve ??= e.reserve // later allocations never change it (old logs repeat it)
      if (e.from_unit_id) {
        const p = unit(s, e.from_unit_id, e)
        p.budget.delegated = add(p.budget.delegated, e.amount)
        touch(s, e.from_unit_id, e)
      }
      break
    }
    case 'budget_consumed': {
      const u = unit(s, e.unit_id!, e)
      u.budget.spent = add(u.budget.spent, e.amount)
      if (u.budget.own) u.budget.own = sub(u.budget.own, e.amount)
      for (const id of [u.id, ...ancestors(s, u.id)]) spendInTree(s.units[id], e.amount, e.ts)
      s.totals.spent = add(s.totals.spent, e.amount)
      break
    }
    case 'budget_requested':
      unit(s, e.unit_id!, e).request = { event: e, spent: unit(s, e.unit_id!, e).budget.spent, decision: null }
      break
    case 'budget_request_decided': {
      const r = unit(s, e.unit_id!, e).request
      if (r?.event.request_id === e.request_id) r.decision = { granted: !!e.granted, reason: e.reason }
      break
    }
    case 'budget_returned': {
      const u = unit(s, e.unit_id!, e)
      const back = { ...e.amount, seconds: 0 } // time is a shared deadline: it can't be handed back
      u.budget.allocated = sub(u.budget.allocated, back)
      const to = unit(s, e.to_unit_id, e)
      to.budget.delegated = sub(to.budget.delegated, back)
      touch(s, e.to_unit_id, e)
      break
    }
    case 'reserve_drawn': {
      const u = unit(s, e.unit_id!, e)
      u.budget.allocated = add(u.budget.allocated, e.amount)
      const from = unit(s, e.from_unit_id, e)
      from.budget.reserve = sub(from.budget.reserve ?? ZERO, e.amount)
      from.budget.delegated = add(from.budget.delegated, e.amount)
      touch(s, e.from_unit_id, e)
      break
    }
    case 'budget_topped_up': {
      const rootId = e.unit_id ?? s.project.rootUnitId
      if (rootId) {
        const r = unit(s, rootId, e)
        r.budget.allocated = add(r.budget.allocated, e.amount)
      }
      s.project.budget = add(s.project.budget, e.amount)
      const cr = e.change_request_id ? s.changeRequests[e.change_request_id] : undefined
      if (cr) cr.topUp = e.amount
      break
    }

    // ------------------------------------------------------------ signals and approvals
    case 'algedonic_signal_raised':
      s.signals.push({
        id: e.signal_id,
        unitId: e.unit_id,
        trigger: e.trigger,
        detail: e.detail,
        seq: e.seq,
        ts: e.ts,
        approvalId: null,
      })
      break
    case 'approval_requested': {
      // Linked by id; older streams without the ids fall back to the oldest unlinked card.
      let changeRequestId: string | null = e.change_request_id ?? null
      let signalId: string | null = e.signal_id ?? null
      if (e.kind === 'change_request' && !changeRequestId) {
        changeRequestId = s.changeRequestOrder.find((id) => !s.changeRequests[id].approvalId) ?? null
      }
      if (e.kind === 'signal' && !signalId) {
        signalId = [...s.signals].reverse().find((x) => !x.approvalId && (!e.unit_id || x.unitId === e.unit_id))?.id ?? null
      }
      if (changeRequestId && s.changeRequests[changeRequestId]) s.changeRequests[changeRequestId].approvalId = e.approval_id
      const sig = signalId ? s.signals.find((x) => x.id === signalId) : undefined
      if (sig) sig.approvalId = e.approval_id
      s.approvals[e.approval_id] = {
        id: e.approval_id,
        unitId: e.unit_id,
        kind: e.kind,
        title: e.title,
        detail: e.detail,
        toolName: e.tool_name ?? null,
        toolInput: (e.tool_input as Record<string, unknown> | null | undefined) ?? null,
        options: e.options ?? [],
        requestedSeq: e.seq,
        requestedTs: e.ts,
        status: 'pending',
        resolution: null,
        changeRequestId,
        signalId,
      }
      s.approvalOrder.push(e.approval_id)
      break
    }
    case 'approval_resolved': {
      const a = s.approvals[e.approval_id]
      if (a) {
        a.status = e.approved ? 'approved' : 'denied'
        a.resolution = { seq: e.seq, ts: e.ts, scope: e.scope ?? null, choice: e.choice ?? '', note: e.note ?? '' }
        if (a.changeRequestId) {
          const cr = s.changeRequests[a.changeRequestId]
          if (cr && cr.status === 'queued') cr.status = e.approved ? 'approved' : 'denied'
        }
      }
      break
    }
    case 'policy_violation_blocked':
      s.policyViolations.push({ seq: e.seq, unitId: e.unit_id, toolName: e.tool_name, detail: e.detail })
      break

    // ------------------------------------------------------------ agent calls
    case 'agent_call_started': {
      const u = unit(s, e.unit_id!, e)
      // The call is drawn on the functions that ran it: a parent's S3* auditing a worker sits on the parent.
      const acting = unit(s, actingUnitOf(s, e.unit_id!, e.role, (e as { acting_unit_id?: string | null }).acting_unit_id), e)
      acting.activeCalls[e.call_id] = {
        callId: e.call_id,
        aboutUnitId: u.id,
        role: e.role,
        model: e.model,
        purpose: e.purpose,
        startedSeq: e.seq,
        startedTs: e.ts,
      }
      u.callCount += 1
      s.totals.calls += 1
      markActive(s, acting.id, e.role, e.seq)
      break
    }
    case 'agent_call_finished': {
      const u = unit(s, e.unit_id!, e)
      const holder = u.activeCalls[e.call_id] ? u : (Object.values(s.units).find((x) => x.activeCalls[e.call_id]) ?? u)
      const started = holder.activeCalls[e.call_id]
      delete holder.activeCalls[e.call_id]
      if (!e.ok) {
        s.totals.failedCalls += 1
        u.lastFailure = { role: e.role, purpose: started?.purpose ?? '', error: e.error || 'the call failed', seq: e.seq, ts: e.ts }
      } else if (u.lastFailure?.role === e.role) {
        u.lastFailure = null
      }
      markActive(s, holder.id, e.role, e.seq)
      break
    }
    // ------------------------------------------------------------ driver failures (stalls until retried)
    case 'driver_failed': {
      const u = unit(s, e.unit_id!, e)
      u.driverFailures.push({ seq: e.seq, ts: e.ts, role: e.role, triggerSeq: e.trigger_seq, error: e.error, retryable: e.retryable ?? true })
      markActive(s, u.id, e.role, e.seq)
      break
    }
    case 'driver_retried': {
      const u = unit(s, e.unit_id!, e)
      u.driverFailures = u.driverFailures.filter((f) => f.seq !== e.failure_seq)
      if (u.lastFailure?.role === e.role) u.lastFailure = null
      markActive(s, u.id, e.role, e.seq)
      break
    }
    case 'rate_limit_paused':
      s.project.rateLimit = { resumeAt: e.resume_at ?? null, detail: e.detail, seq: e.seq }
      break
    case 'rate_limit_resumed':
      s.project.rateLimit = null
      break

    // ------------------------------------------------------------ follow-ups
    case 'follow_up_received':
      s.followUps[e.follow_up_id] = {
        id: e.follow_up_id,
        text: e.text,
        seq: e.seq,
        ts: e.ts,
        classification: null,
        overriddenByUser: false,
        answer: null,
        changeRequestId: null,
      }
      s.followUpOrder.push(e.follow_up_id)
      break
    case 'follow_up_classified': {
      const f = s.followUps[e.follow_up_id]
      if (f) {
        f.classification = e.classification
        f.overriddenByUser = e.overridden_by_user ?? false
      }
      if (s.project.rootUnitId) markActive(s, s.project.rootUnitId, 's5', e.seq)
      break
    }
    case 'question_answered': {
      const f = s.followUps[e.follow_up_id]
      if (f) f.answer = { seq: e.seq, ts: e.ts, text: e.answer }
      break
    }
    case 'change_request_queued': {
      s.changeRequests[e.change_request_id] = {
        id: e.change_request_id,
        followUpId: e.follow_up_id,
        text: e.text,
        position: e.position,
        edited: false,
        status: 'queued',
        queuedSeq: e.seq,
        queuedTs: e.ts,
        approvalId: null,
        topUp: null,
        routes: [],
        startCommit: null,
        endCommit: null,
        startedSeq: null,
        completedSeq: null,
      }
      s.changeRequestOrder.push(e.change_request_id)
      const f = s.followUps[e.follow_up_id]
      if (f) f.changeRequestId = e.change_request_id
      break
    }
    case 'change_request_edited': {
      const cr = e.change_request_id ? s.changeRequests[e.change_request_id] : undefined
      if (cr) {
        cr.text = e.text
        cr.edited = true
      }
      break
    }
    case 'change_request_withdrawn': {
      const cr = e.change_request_id ? s.changeRequests[e.change_request_id] : undefined
      if (cr) cr.status = 'withdrawn'
      break
    }
    case 'change_request_started': {
      const cr = e.change_request_id ? s.changeRequests[e.change_request_id] : undefined
      // a change request reopens a cancelled project (as the engine's projection does)
      if (s.project.status !== 'running') reopen(s)
      if (cr) {
        cr.status = 'running'
        cr.startedSeq = e.seq
        const snap = s.snapshots[s.snapshots.length - 1]
        if (snap && snap.label.includes(cr.id)) cr.startCommit = snap.commit
      }
      break
    }
    case 'change_routed': {
      const cr = e.change_request_id ? s.changeRequests[e.change_request_id] : undefined
      if (cr) cr.routes.push({ seq: e.seq, route: e.route })
      if (e.route.to_existing_child && s.units[e.route.to_existing_child]) s.units[e.route.to_existing_child].cancelled = false
      touch(s, e.route.at_unit_id, e)
      if (e.route.to_existing_child) touch(s, e.route.to_existing_child, e)
      markActive(s, e.route.at_unit_id, 's3', e.seq)
      break
    }
    case 'change_request_completed': {
      const cr = e.change_request_id ? s.changeRequests[e.change_request_id] : undefined
      if (cr) {
        cr.status = 'completed'
        cr.completedSeq = e.seq
        const snap = s.snapshots[s.snapshots.length - 1]
        if (snap && snap.label.includes(cr.id)) cr.endCommit = snap.commit
      }
      break
    }

    // ------------------------------------------------------------ workspace and outputs
    case 'workspace_snapshotted':
      s.snapshots.push({ seq: e.seq, ts: e.ts, commit: e.commit, label: e.label })
      for (const cr of Object.values(s.changeRequests)) {
        if (e.label === `change request ${cr.id} start`) cr.startCommit = e.commit
        if (e.label === `change request ${cr.id} end`) cr.endCommit = e.commit
      }
      break
    case 'workspace_rolled_back':
      s.rollbacks.push({ seq: e.seq, toCommit: e.to_commit })
      break
    case 'deliverable_manifest_written':
      s.manifest = e.manifest
      break
    case 'deliverable_run_started':
      s.deliverableRuns[e.run_id] = {
        runId: e.run_id,
        index: e.index,
        command: e.command,
        startedSeq: e.seq,
        startedTs: e.ts,
        finished: null,
      }
      s.deliverableRunOrder.push(e.run_id)
      break
    case 'deliverable_run_finished': {
      const r = s.deliverableRuns[e.run_id]
      if (r) r.finished = { seq: e.seq, ts: e.ts, exitCode: e.exit_code ?? null, logPath: e.log_path }
      break
    }
    case 'failure_analysed':
      s.failure = e.analysis
      for (const id of e.analysis.failed_unit_ids) unit(s, id, e).failed = true
      for (const id of e.analysis.failed_unit_ids) touch(s, id, e)
      break
    case 'run_report_written':
      s.runReportPath = e.path
      if (e.unfinished) s.unfinished = e.unfinished // the report after the failure analysis doesn't repeat it
      break
  }
  if (BUDGET_MOVES.has(e.type)) settle(s)
  for (const o of outcomesOf(e, s)) s.units[o.unit].outcomes[o.role] = o.outcome
  return s
}

function markActive(s: SutraState, unitId: string | null | undefined, role: string, seq: number) {
  if (!unitId) return
  const u = s.units[unitId]
  if (u) u.lastActive[role as keyof UnitModel['lastActive']] = seq
}

/** The project reopened (a change request started, or it is running or ready again): nothing is cancelled now. */
function reopen(s: SutraState): void {
  s.project.cancelled = false
  for (const u of Object.values(s.units)) u.cancelled = false
}

export function subtree(s: SutraState, id: string): string[] {
  const out: string[] = []
  const walk = (x: string) => {
    if (!s.units[x]) return
    out.push(x)
    for (const c of s.units[x].children) walk(c)
  }
  walk(id)
  return out
}

/** Fold a list of events (already in seq order) into a fresh state. */
export function foldEvents(events: readonly SutraEvent[], projectId = ''): SutraState {
  const s = emptyState(projectId)
  for (const e of events) applyEvent(s, e)
  return s
}
