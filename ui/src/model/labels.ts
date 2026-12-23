import type {
  AlgedonicTrigger,
  ApprovalKind,
  Decision as ContractReviewDecision,
  LimitKind,
  ProjectStatus,
  Remedy,
  Role,
  Trigger as ContractReviewTrigger,
  UnitState,
} from '@/contracts/types'
import { bundle, money, plural } from '@/lib/format'
import { onlyUnchecked } from '@/lib/short'
import type { SutraEvent } from './events'
import { changedUnits } from './changes'
import { unitCode } from './unit-code'
import type { SutraState } from './state'

export const STATE_LABEL: Record<UnitState, string> = {
  working: 'Working',
  delivered: 'Delivered',
  accepted: 'Accepted',
  final: 'Final',
}

export const PROJECT_STATUS_LABEL: Record<ProjectStatus, string> = {
  intake: 'Intake',
  running: 'Running',
  ready: 'Ready',
  failed: 'Failed',
}

export const ROLE_LABEL: Record<Role, string> = {
  leaf: 'Worker',
  s2: 'Coordinator (S2)',
  s3: 'Manager (S3)',
  's3*': 'Auditor (S3*)',
  s4: 'Strategist (S4)',
  s5: 'Policy (S5)',
}

export const ROLE_SHORT: Record<Role, string> = {
  leaf: 'Worker',
  s2: 'S2',
  s3: 'S3',
  's3*': 'S3*',
  s4: 'S4',
  s5: 'S5',
}

export const REVIEW_TRIGGER_LABEL: Record<ContractReviewTrigger, string> = {
  repeated_failure: 'Repeated failed audits',
  leaf_blocked: 'Worker blocked',
  continues_exhausted: 'Out of continues',
  empty_note: 'Empty note',
}

export const LIMIT_LABEL: Record<LimitKind, string> = {
  too_much_work: 'Too much work for one worker',
  too_much_at_once: 'Too much to keep in view at once',
  too_slow: 'One worker takes too long',
  missing_information: 'Information is missing',
  missing_tool: 'A tool or access is missing',
  wrong_requirement: "A requirement can't be met as written",
  short_budget: 'The budget is too small',
  repeated_failure: 'The same fault keeps coming back',
  lost_thread: 'The worker has lost track',
}

export const REMEDY_LABEL: Record<Remedy, string> = {
  go_on: 'Carry on as it is',
  guide: 'Give the worker advice',
  fresh_worker: 'A new worker takes over from its notes',
  budget: 'Give it more budget',
  review_contract: 'Look at the requirement again',
  ask_user: 'Ask you',
  split: 'Split the work',
}

export const REVIEW_DECISION_LABEL: Record<ContractReviewDecision, string> = {
  revise: 'Revised',
  guide: 'Guided',
  escalate: 'Escalated',
}

/** The parts of an audit summary (sutra/vsm/drivers/audit.py writes the prefixes and the trailing key). */
/** The reason the project ends with when you chose "deliver what exists" (core/events.py DELIVERED_UNFINISHED). */
export const DELIVERED_UNFINISHED = 'Delivered unfinished at your request'

export interface AuditSummary {
  /** Resubmitted with the same files and contract, so the previous audit stands. */
  unchanged: boolean
  /** Sutra's own code checks that failed ("Sutra's code checks failed: a; b"), or null if none did. */
  codeChecks: string[] | null
  /** What S3* said, without Sutra's bookkeeping. */
  text: string
}

// The two notes are only in older logs; newer audits say it with `repeated` and `fingerprint`.
const UNCHANGED = 'Resubmitted unchanged (same files, same contract), so the last audit stands: '
const CODE_FAILED = "Sutra's code checks failed"
const SEEN_KEY = /\n?Sutra audited files and contract [0-9a-f]{12}\s*$/

export function parseAuditSummary(summary: string, repeated = false): AuditSummary {
  let rest = summary.replace(SEEN_KEY, '')
  const noted = rest.startsWith(UNCHANGED)
  if (noted) rest = rest.slice(UNCHANGED.length)
  // Newer audits write it as the last line, older ones as the first.
  const lines = rest.split('\n')
  const at = lines.findIndex((l) => l.startsWith(CODE_FAILED))
  const codeChecks = at < 0 ? null : lines.splice(at, 1)[0].slice(CODE_FAILED.length).replace(/^\s*[:.]\s*/, '').split(/;\s*/).filter(Boolean)
  return { unchanged: repeated || noted, codeChecks, text: lines.join('\n').trim() }
}

export const TRIGGER_LABEL: Record<AlgedonicTrigger, string> = {
  low_budget: 'Low budget',
  policy_violation: 'Policy violation',
  repeated_audit_failure: 'Repeated audit failure',
  s3_s4_deadlock: 'S3 and S4 deadlock',
  limit_exceeded: 'Limit exceeded',
}

export const APPROVAL_KIND_LABEL: Record<ApprovalKind, string> = {
  design: 'Design',
  permission: 'Permission',
  escalation: 'Escalation',
  signal: 'Algedonic signal',
  change_request: 'Change request',
}

export type EventTone = 'neutral' | 'info' | 'good' | 'warn' | 'bad' | 'muted'

/** A one-line, human description of an event for timelines. */
export function describe(e: SutraEvent, s?: SutraState): { text: string; tone: EventTone; quiet?: boolean } {
  const name = (id: string | null | undefined) => (id && s?.units[id]?.title) || id || 'project'
  /** "S1.2" when the unit has a code, else its title. */
  const code = (id: string | null | undefined) => (id && s ? unitCode(s, id) : null) ?? name(id)
  switch (e.type) {
    case 'project_created':
      return { text: `Project created: ${e.goal}`, tone: 'neutral' }
    case 'project_status_changed':
      return {
        text: `Project is ${PROJECT_STATUS_LABEL[e.status]}${e.reason ? `: ${e.reason}` : ''}`,
        tone: e.status === 'failed' ? 'bad' : e.status === 'ready' ? 'good' : 'info',
      }
    case 'project_paused':
      return { text: e.unit_id ? `${name(e.unit_id)} paused` : 'Project paused', tone: 'warn' }
    case 'project_resumed':
      return { text: e.unit_id ? `${name(e.unit_id)} resumed` : 'Project resumed', tone: 'info' }
    case 'project_cancelled':
      return { text: e.unit_id ? `${name(e.unit_id)} cancelled` : 'Project cancelled', tone: 'bad' }
    case 'intake_questions_asked':
      return { text: `S5 asked ${e.questions.questions?.length ?? 0} clarifying question(s)`, tone: 'info' }
    case 'intake_answered':
      return { text: 'You answered the intake questions', tone: 'neutral' }
    case 'identity_proposed':
      return { text: 'Identity statement proposed', tone: 'info' }
    case 'design_proposed':
      return {
        text: e.structure
          ? `First structure proposed: ${e.structure.children.map((c) => c.title).join(', ')}`
          : 'Design proposed: the root unit does the work itself',
        tone: 'info',
      }
    case 'child_identity_written':
      return { text: `${name(e.unit_id)} got its brief from the parent (S5 of ${name(e.written_by)})`, tone: 'neutral' }
    case 'change_request_edited':
      return { text: `You edited a queued change request: ${e.text}`, tone: 'neutral' }
    case 'change_request_withdrawn':
      return { text: 'You withdrew a queued change request', tone: 'muted' }
    case 'design_decided':
      return {
        text: e.approved ? 'You approved the design' : e.edit_notes ? 'You asked for a redesign' : 'You cancelled the design',
        tone: e.approved ? 'good' : 'warn',
      }
    case 'unit_created':
      return { text: `${e.title} created${e.parent_id ? ` under ${name(e.parent_id)}` : ''}`, tone: 'info' }
    case 'unit_kind_changed':
      return e.kind === 'viable'
        ? { text: `${code(e.unit_id)} became a viable system`, tone: 'info' }
        : { text: `${code(e.unit_id)} is a worker again`, tone: 'neutral' }
    case 'contract_signed': {
      const id = e.contract.unit_id || e.unit_id
      const version = s?.units[id ?? '']?.contractVersions.findIndex((v) => v.seq === e.seq) ?? -1
      return version > 0
        ? { text: `Contract revised with ${name(id)}: ${e.contract.goal}`, tone: 'info' }
        : { text: `Contract signed with ${name(id)}: ${e.contract.goal}`, tone: 'neutral' }
    }
    case 'unit_held':
      return { text: `${name(e.unit_id)} is waiting for your note: ${e.reason}`, tone: 'warn' }
    case 'unit_released':
      return e.by === 'note'
        ? { text: `You sent ${name(e.unit_id)} a note${e.note ? `: ${e.note}` : ''}`, tone: 'info' }
        : e.by === 'stop'
          ? { text: `You stopped ${name(e.unit_id)}`, tone: 'bad' }
          : { text: `${name(e.unit_id)} picked up new work and carries on`, tone: 'info' }
    case 'contract_review_requested':
      return {
        text: `${name(e.parent_unit_id)} reviewing ${e.criterion_id ? `criterion ${e.criterion_id}` : 'the contract'} of ${name(e.unit_id)} (${REVIEW_TRIGGER_LABEL[e.trigger].toLowerCase()}): ${e.reason}`,
        tone: 'warn',
      }
    case 'contract_reviewed':
      return {
        text: `${REVIEW_DECISION_LABEL[e.decision]} ${name(e.unit_id)}'s contract${e.notes ? `: ${e.notes}` : ''}`,
        tone: e.decision === 'escalate' ? 'bad' : 'info',
      }
    case 'analysis_recorded':
      return { text: `S4 analysis: ${e.analysis.activities.map((a) => a.name).join(', ')}`, tone: 'neutral' }
    case 'split_proposed':
      return {
        text: `${name(e.unit_id)} proposed a split into ${e.proposal.children.length}${e.mid_work ? ' while working' : ''}`,
        tone: 'info',
      }
    case 'split_weighed':
      return { text: `${name(e.unit_id)}: ${e.weighing.divide ? 'splitting is worth it' : 'one worker does it'}. ${e.weighing.reason}`, tone: 'info' }
    case 'limit_reported':
      return { text: `${name(e.unit_id)} is stuck. ${LIMIT_LABEL[e.limit.kind]}: ${e.limit.evidence}`, tone: 'warn' }
    case 'limit_decided':
      return { text: `What ${name(e.unit_id)} does now: ${REMEDY_LABEL[e.remedy].toLowerCase()}. ${e.reason}`, tone: 'info' }
    case 'split_decided':
      return {
        text: `${name(e.decided_by)} S3 ${e.verdict.verdict === 'approve' ? 'approved' : e.verdict.again ? 'sent back' : e.verdict.verdict === 'reject' ? 'rejected' : 'countered'} the split${e.verdict.again ? ' plan to be corrected' : ''}`,
        tone: e.verdict.verdict === 'approve' ? 'good' : 'warn',
      }
    case 'unit_state_changed':
      return {
        text: `${name(e.unit_id)} is ${STATE_LABEL[e.state]}${e.reason ? `: ${e.reason}` : ''}`,
        tone: e.state === 'working' && e.reason ? 'warn' : e.state === 'working' ? 'info' : 'good',
      }
    case 'check_recorded':
      return {
        text: `${name(e.unit_id)} ${e.passed ? 'passed' : 'failed'} the ${e.level} check`,
        tone: e.passed ? 'good' : 'bad',
        quiet: e.passed,
      }
    case 'interface_registered':
      return { text: `Interface registered: ${e.interface.name}`, tone: 'neutral' }
    case 'interface_published':
      return { text: `Interface published${e.valid ? '' : ' with problems'}`, tone: e.valid ? 'good' : 'bad' }
    case 'unit_blocked':
      return { text: `${name(e.unit_id)} is waiting for an interface`, tone: 'warn' }
    case 'unit_unblocked':
      return { text: `${name(e.unit_id)} is unblocked`, tone: 'info' }
    case 'board_decision_posted':
      return { text: `Decision posted: ${e.decision.text}`, tone: 'neutral' }
    case 's2_message_posted':
      return { text: `S2: ${e.text}`, tone: 'neutral' }
    case 'conflict_raised':
      return { text: `Conflict: ${e.conflict.description}`, tone: 'warn' }
    case 'conflict_resolved':
      return { text: `Conflict resolved: ${e.resolution}`, tone: 'good' }
    case 'progress_reported':
      return { text: `${name(e.unit_id)}: ${e.text}`, tone: 'neutral' }
    case 'deliverable_submitted':
      return { text: `${name(e.unit_id)} submitted: ${e.summary}`, tone: 'info' }
    case 'audit_completed':
      return {
        text: auditText(e.result.passed ? 'passed' : onlyUnchecked(e.result) ? "couldn't check all of" : 'rejected', name(e.unit_id), name(e.result.unit_id), parseAuditSummary(e.result.summary, e.repeated)),
        tone: e.result.passed ? 'good' : onlyUnchecked(e.result) ? 'warn' : 'bad',
      }
    case 'rework_routed':
      return { text: `Rework sent to ${name(e.to_unit_id)}: ${e.reason}`, tone: 'warn' }
    case 'integration_completed': {
      const n = Object.keys(e.copied ?? {}).length
      return { text: `${name(e.unit_id)} integrated${n ? ` (Sutra copied ${plural(n, 'file')})` : ''}: ${e.summary}`, tone: 'info' }
    }
    case 'estimate_recorded':
      return { text: `${name(e.unit_id)} estimated at ${bundle(e.estimate.expected)}: ${e.reason}`, tone: 'muted', quiet: true }
    case 'budget_planned':
      return { text: `${name(e.unit_id)} planned the budget of ${plural(e.units.length, 'unit')}`, tone: 'muted', quiet: true }
    case 'shortage_accepted':
      return { text: 'You chose to go on without enough budget', tone: 'warn' }
    case 'budget_allocated':
      return { text: `${name(e.unit_id)} allocated ${bundle(e.amount)}`, tone: 'muted', quiet: true }
    case 'budget_consumed':
      return { text: `${name(e.unit_id)} ${e.role} spent ${money(e.amount.cost_usd)}`, tone: 'muted', quiet: true }
    case 'budget_returned':
      return { text: `${name(e.unit_id)} returned ${money(e.amount.cost_usd)}`, tone: 'muted', quiet: true }
    case 'reserve_drawn':
      return { text: `${name(e.unit_id)} drew ${money(e.amount.cost_usd)} from ${name(e.from_unit_id)} (${e.reason})`, tone: 'muted', quiet: true }
    case 'budget_topped_up':
      return { text: `Budget topped up by ${money(e.amount.cost_usd)}`, tone: 'info' }
    case 'algedonic_signal_raised':
      return { text: `Algedonic signal: ${e.detail}`, tone: 'bad' }
    case 'approval_requested':
      return { text: `Needs your approval: ${e.title}`, tone: 'warn' }
    case 'approval_resolved':
      if (e.choice === 'closed') return { text: `Closed, no answer needed${e.note ? `: ${e.note}` : ''}`, tone: 'muted' }
      return {
        text: `${e.approved ? 'Approved' : 'Denied'}${e.scope ? ` (${e.scope === 'once' ? 'once' : `for this ${e.scope}`})` : e.choice ? ` (${e.choice})` : ''}`,
        tone: e.approved ? 'good' : 'bad',
      }
    case 'policy_violation_blocked':
      return { text: `Blocked ${e.tool_name}: ${e.detail}`, tone: 'bad' }
    case 'agent_call_started':
      return { text: `${name(e.unit_id)} ${ROLE_SHORT[e.role]} started: ${e.purpose}`, tone: 'muted', quiet: true }
    case 'agent_call_finished':
      return {
        text: `${name(e.unit_id)} ${ROLE_SHORT[e.role]} ${e.ok ? 'finished' : `failed: ${e.error}`}`,
        tone: e.ok ? 'muted' : 'bad',
        quiet: e.ok,
      }
    case 'role_split':
      return { text: `${name(e.unit_id)} ${ROLE_SHORT[e.role]} split its own job by ${e.split.axis}: ${e.split.parts.map((p) => p.title).join(', ')}`, tone: 'info' }
    case 'driver_failed':
      return { text: `${ROLE_LABEL[e.role]} couldn't finish${s && e.unit_id ? ` in ${s.units[e.unit_id]?.title ?? e.unit_id}` : ''}: ${e.error}`, tone: 'bad' }
    case 'driver_retried':
      return { text: `${ROLE_LABEL[e.role]} retried`, tone: 'info' }
    case 'rate_limit_paused':
      return { text: `Rate limited: ${e.detail}`, tone: 'warn' }
    case 'rate_limit_resumed':
      return { text: 'Resumed after rate limit', tone: 'info' }
    case 'follow_up_received':
      return { text: `You: ${e.text}`, tone: 'neutral' }
    case 'follow_up_classified':
      return { text: `Classified as a ${e.classification.kind === 'question' ? 'question' : 'change request'}`, tone: 'muted' }
    case 'question_answered':
      return { text: `Answered: ${e.answer}`, tone: 'neutral' }
    case 'change_request_queued':
      return { text: `Change request queued: ${e.text}`, tone: 'info' }
    case 'change_request_started':
      return { text: `Applying the change: ${s?.changeRequests[e.change_request_id]?.text ?? ''}`, tone: 'info' }
    case 'change_routed': {
      const who = e.route.to_existing_child ? name(e.route.to_existing_child) : `New unit ${e.route.new_child?.title}`
      return { text: `${who} gets the change: ${e.route.reason}`, tone: 'info' }
    }
    case 'change_request_completed': {
      const cr = s?.changeRequests[e.change_request_id]
      const units = s && cr ? changedUnits(cr, s) : []
      return { text: units.length ? `The change is in. Changed: ${units.join(', ')}` : 'The change is in', tone: 'good' }
    }
    case 'workspace_snapshotted':
      return { text: `Snapshot ${e.commit.slice(0, 7)}: ${e.label}`, tone: 'muted' }
    case 'workspace_rolled_back':
      return { text: `Rolled back to ${e.to_commit.slice(0, 7)}`, tone: 'warn' }
    case 'deliverable_manifest_written':
      return { text: `Deliverable manifest written: ${e.manifest.items.length} item(s)`, tone: 'good' }
    case 'deliverable_run_started':
      return { text: `You ran ${e.command}`, tone: 'info' }
    case 'deliverable_run_finished':
      return {
        text: e.exit_code === null || e.exit_code === undefined ? 'Run stopped' : `Run exited with code ${e.exit_code}`,
        tone: e.exit_code === 0 ? 'good' : e.exit_code === null || e.exit_code === undefined ? 'muted' : 'bad',
      }
    case 'failure_analysed':
      return { text: `Failure analysed: ${e.analysis.cause}`, tone: 'bad' }
    case 'run_report_written':
      return e.unfinished
        ? { text: `Unfinished work is in ${e.unfinished}/`, tone: 'warn' }
        : { text: 'Run report written', tone: 'good' }
    default: {
      const unknown = e as { type: string }
      if ((e as { message_ref?: string }).message_ref === 'library') return { text: 'S4 took work from the library', tone: 'neutral' }
      if (unknown.type === 'attachments_added') return { text: 'You attached files', tone: 'neutral' }
      return { text: unknown.type.replace(/_/g, ' '), tone: 'muted' }
    }
  }
}

function auditText(verdict: string, auditor: string, subject: string, a: AuditSummary) {
  const said = a.text ? `: ${a.text}` : ''
  if (a.codeChecks) return `Sutra's code checks failed for ${subject}: ${a.codeChecks.join('; ')}${a.text ? `. The Auditor also said: ${a.text}` : ''}`
  if (a.unchanged) return `${subject} resubmitted unchanged; ${auditor}'s last audit stands${said}`
  return `${auditor}'s Auditor ${verdict} ${subject}${said}`
}

/** Events worth a marker on the replay scrubber. */
export function milestoneOf(e: SutraEvent): { tone: EventTone; label: string } | null {
  switch (e.type) {
    case 'unit_created':
      return { tone: 'info', label: `${e.title} created` }
    case 'split_decided':
      return { tone: 'info', label: 'Split decided' }
    case 'limit_reported':
      return { tone: 'warn', label: 'A worker is stuck' }
    case 'algedonic_signal_raised':
      return { tone: 'bad', label: 'Algedonic signal' }
    case 'approval_requested':
      return { tone: 'warn', label: e.title }
    case 'audit_completed':
      if (onlyUnchecked(e.result)) return { tone: 'warn', label: "Couldn't check everything" }
      return e.result.passed ? null : { tone: 'bad', label: parseAuditSummary(e.result.summary).codeChecks ? 'Code checks failed' : 'Audit rejected' }
    case 'contract_review_requested':
      return { tone: 'warn', label: 'Contract review' }
    case 'unit_held':
      return { tone: 'warn', label: 'Waiting for your note' }
    case 'unit_released':
      return e.by === 'stop' ? { tone: 'bad', label: 'Unit stopped' } : null
    case 'contract_reviewed':
      return { tone: e.decision === 'escalate' ? 'bad' : 'info', label: `Contract ${REVIEW_DECISION_LABEL[e.decision].toLowerCase()}` }
    case 'conflict_raised':
      return { tone: 'warn', label: 'Conflict' }
    case 'driver_failed':
      return { tone: 'bad', label: `${e.role.toUpperCase()} couldn't finish` }
    case 'project_status_changed':
      return { tone: e.status === 'failed' ? 'bad' : e.status === 'ready' ? 'good' : 'info', label: PROJECT_STATUS_LABEL[e.status] }
    case 'change_request_started':
      return { tone: 'info', label: 'Change request' }
    default:
      return null
  }
}
