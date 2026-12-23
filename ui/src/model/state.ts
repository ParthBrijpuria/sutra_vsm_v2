import type {
  AlgedonicTrigger,
  ApprovalKind,
  ApprovalScope,
  AuditResult,
  BoardDecision,
  BudgetBundle,
  BudgetRequested,
  ResourceEstimate,
  ChangeRoute,
  CheckLevel,
  Conflict,
  Contract,
  Decision as ContractReviewDecision,
  Trigger as ContractReviewTrigger,
  DeliverableManifest,
  DesignPlan,
  FailureAnalysis,
  FollowUpClassification,
  IdentityStatement,
  IntakeQuestion,
  LimitReported,
  LimitDecided,
  InterfaceSpec,
  Policy,
  ProjectStatus,
  Role,
  RubricVerdict,
  S4Analysis,
  SplitProposal,
  SplitWeighing,
  UnitKind,
  UnitState,
} from '@/contracts/types'
import type { Outcome } from './vsm'

export type Bundle = BudgetBundle

export const ZERO: Bundle = { cost_usd: 0, turns: 0, seconds: 0 }

export interface UnitBudgetModel {
  /** What it holds now: allocated, topped up and drawn, less what it returned. */
  allocated: Bundle
  /** Kept for its own remaining work since its units were planned; its spending uses it up. Null: never planned. */
  own: Bundle | null
  /** Set by the first allocation (null before it), lowered by draws. Once planned: the pot for whichever unit runs over. */
  reserve: Bundle | null
  /** What its child units hold of it. */
  delegated: Bundle
  /** Spent by this unit's own agent calls. */
  spent: Bundle
  /** Spent by this unit and everything below it. Its seconds count calls side by side once. */
  treeSpent: Bundle
  /** Taken from it for what others overspent, until a top-up covers it. */
  absorbed: Bundle
  /** When calls ran in this unit or below it: [start, end] in epoch seconds, merged. */
  busy: [number, number][]
}

/** A unit asking for more budget. `spent`: by the unit itself when it asked. */
export interface BudgetRequestModel {
  event: BudgetRequested
  spent: Bundle
  decision: { granted: boolean; reason: string } | null
}

/** A worker saying what stops it. It waits until its parent (the root: itself) has decided. */
export interface LimitReportModel {
  event: LimitReported
  decision: LimitDecided | null
}

export interface ActiveCall {
  callId: string
  role: Role
  /** The unit the call is about; it sits on the acting unit (whose function ran), which may be another unit. */
  aboutUnitId: string
  model: string
  purpose: string
  startedSeq: number
  startedTs: string
}

export interface AuditRecord {
  seq: number
  ts: string
  /** The unit whose S3* ran the audit. */
  auditor: string
  result: AuditResult
  /** No new audit: the last failure, repeated for identical work. */
  repeated: boolean
}

/** One signed version of a unit's contract. A later contract_signed for the same unit is a revision. */
export interface ContractVersion {
  seq: number
  ts: string
  contract: Contract
}

/** A parent S3's review of a child's contract (contract_review_requested, then contract_reviewed). */
export interface ContractReviewModel {
  seq: number
  ts: string
  parentId: string
  criterionId: string | null
  trigger: ContractReviewTrigger
  reason: string
  outcome: { seq: number; ts: string; decision: ContractReviewDecision; notes: string } | null
}

export interface UnitModel {
  id: string
  parentId: string | null
  depth: number
  title: string
  path: string
  kind: UnitKind
  /** When the unit became a viable system (its split approved); null while it is a worker. */
  viableSeq: number | null
  state: UnitState
  checks: Partial<Record<CheckLevel, boolean>>
  policy: Policy
  contract: Contract | null
  /** Every signed contract, oldest first; `contract` is the last. */
  contractVersions: ContractVersion[]
  /** Reviews of this unit's contract by its parent's S3, oldest first. */
  contractReviews: ContractReviewModel[]
  analysis: S4Analysis | null
  createdSeq: number
  createdTs: string
  /** Children in creation order. */
  children: string[]
  budget: UnitBudgetModel
  /** What its work needs; the last one counts. `ownWork`: it has split, so only what it still does itself. */
  estimates: { seq: number; estimate: ResourceEstimate; ownWork: boolean; spentBefore: Bundle }[]
  /** Its latest request for more budget. */
  request: BudgetRequestModel | null
  /** What it reported as stopping it, oldest first. */
  limitReports: LimitReportModel[]
  activeCalls: Record<string, ActiveCall>
  /** The unit's most recent failed call, until a later call of the same role succeeds. */
  lastFailure: { role: Role; purpose: string; error: string; seq: number; ts: string } | null
  /** Held: waiting on the user's note or Stop, with no approval open (unit_held until unit_released). */
  held: { seq: number; ts: string; reason: string } | null
  /** Roles that gave up (driver_failed) and wait for the user's Retry; retried ones are dropped. */
  driverFailures: DriverFailureModel[]
  /** What each role last did ("✓ passed 6/6"), for the VSM view's "just finished" chip (model/vsm.ts). */
  outcomes: Partial<Record<Role, Outcome>>
  /** Last seq each meta-system role (or the leaf) was active. Drives the S2–S5 dots. */
  lastActive: Partial<Record<Role, number>>
  callCount: number
  blockedOn: string[] | null
  paused: boolean
  cancelled: boolean
  failed: boolean
  progress: { seq: number; ts: string; text: string }[]
  submissions: { seq: number; ts: string; summary: string; paths: string[] }[]
  audits: AuditRecord[]
  /** Consecutive failed audits of this unit's deliverable. */
  failedAuditStreak: number
  reworkCount: number
  splits: { seq: number; proposal: SplitProposal; midWork: boolean; verdict?: RubricVerdict; decidedBy?: string; weighing?: SplitWeighing }[]
  integrations: { seq: number; summary: string }[]
  /** Every event that names this unit (seq list, for the unit's event timeline). */
  eventSeqs: number[]
  lastStateReason: string
}

export interface InterfaceModel {
  spec: InterfaceSpec
  /** The unit whose S2 holds the interface (the provider's parent). */
  via: string
  registeredSeq: number
  published: { seq: number; valid: boolean; problems: string[]; path: string } | null
}

export interface ConflictModel {
  conflict: Conflict
  at: string
  detectedBy: 'agent' | 'auto_check'
  raisedSeq: number
  resolution: { seq: number; text: string; escalatedToS3: boolean } | null
}

export interface ApprovalModel {
  id: string
  unitId: string | null
  kind: ApprovalKind
  title: string
  detail: string
  toolName: string | null
  toolInput: Record<string, unknown> | null
  options: string[]
  requestedSeq: number
  requestedTs: string
  status: 'pending' | 'approved' | 'denied'
  resolution: { seq: number; ts: string; scope: ApprovalScope | null; choice: string; note: string } | null
  /** For change-request approvals: the card it belongs to. */
  changeRequestId: string | null
  signalId: string | null
}

export interface SignalModel {
  id: string
  unitId: string | null
  trigger: AlgedonicTrigger
  detail: string
  seq: number
  ts: string
  approvalId: string | null
}

export interface FollowUpModel {
  id: string
  text: string
  seq: number
  ts: string
  classification: FollowUpClassification | null
  overriddenByUser: boolean
  answer: { seq: number; ts: string; text: string } | null
  changeRequestId: string | null
}

export type ChangeRequestStatus = 'queued' | 'approved' | 'running' | 'completed' | 'denied' | 'withdrawn'

export interface ChangeRequestModel {
  id: string
  followUpId: string
  text: string
  /** True once the user edited the text while it was queued. */
  edited: boolean
  position: number
  status: ChangeRequestStatus
  queuedSeq: number
  queuedTs: string
  approvalId: string | null
  topUp: Bundle | null
  routes: { seq: number; route: ChangeRoute }[]
  startCommit: string | null
  endCommit: string | null
  startedSeq: number | null
  completedSeq: number | null
}

export interface SnapshotModel {
  seq: number
  ts: string
  commit: string
  label: string
}

export interface DeliverableRunModel {
  runId: string
  index: number
  command: string
  startedSeq: number
  startedTs: string
  finished: { seq: number; ts: string; exitCode: number | null; logPath: string } | null
}

export interface DriverFailureModel {
  seq: number
  ts: string
  role: Role
  triggerSeq: number
  error: string
  retryable: boolean
}

export interface ProjectModel {
  id: string
  name: string
  goal: string
  workspace: string
  status: ProjectStatus
  statusReason: string
  createdTs: string
  budget: Bundle
  goalBrief: Policy | null
  organisationPolicy: Policy | null
  paused: boolean
  cancelled: boolean
  rateLimit: { resumeAt: string | null; detail: string; seq: number } | null
  rootUnitId: string | null
}

export interface IntakeModel {
  questions: IntakeQuestion[]
  questionsSeq: number | null
  answers: string[] | null
  /** The optional "Anything else?" notes sent with the answers. */
  notes: string
  identity: IdentityStatement | null
  identitySeq: number | null
  analysis: S4Analysis | null
  /** The root contract proposed with the design (shown on the identity card). */
  contract: Contract | null
  /** Root S3's first structure; null when the root does the work itself. */
  structure: SplitProposal | null
  /** One worker compared with that structure; null in old logs and when there was nothing to compare. */
  weighing: SplitWeighing | null
  /** Who gets what if it is approved unchanged; null in old logs and without an estimate. */
  plan: DesignPlan | null
  designSeq: number | null
  /** Feasibility warnings on the proposal, raw (read with `readWarnings`). */
  warnings: unknown
  decision: { approved: boolean; editNotes: string; seq: number } | null
}

export interface SutraState {
  /** Number of events folded so far. */
  count: number
  lastSeq: number
  lastTs: string | null
  project: ProjectModel
  intake: IntakeModel
  units: Record<string, UnitModel>
  unitOrder: string[]
  interfaces: Record<string, InterfaceModel>
  /** Decision boards by owning unit. Superseded decisions stay for history but are no longer in force. */
  boards: Record<string, { seq: number; decision: BoardDecision; supersededSeq: number | null }[]>
  s2Messages: { seq: number; at: string | null; topic: string; text: string; deliveredTo: string[] }[]
  conflicts: Record<string, ConflictModel>
  rework: { seq: number; from: string; to: string; reason: string }[]
  approvals: Record<string, ApprovalModel>
  approvalOrder: string[]
  signals: SignalModel[]
  /** Files sent with messages (`attachments_added`), oldest first. */
  attachments: AttachmentGroup[]
  policyViolations: { seq: number; unitId: string | null; toolName: string; detail: string }[]
  followUps: Record<string, FollowUpModel>
  followUpOrder: string[]
  changeRequests: Record<string, ChangeRequestModel>
  changeRequestOrder: string[]
  snapshots: SnapshotModel[]
  rollbacks: { seq: number; toCommit: string }[]
  manifest: DeliverableManifest | null
  deliverableRuns: Record<string, DeliverableRunModel>
  deliverableRunOrder: string[]
  failure: FailureAnalysis | null
  runReportPath: string | null
  /** A run that ended early: the folder with what exists so far ("" when there is none). */
  unfinished: string
  totals: { spent: Bundle; calls: number; failedCalls: number }
}

export function emptyState(projectId = ''): SutraState {
  return {
    count: 0,
    lastSeq: 0,
    lastTs: null,
    project: {
      id: projectId,
      name: '',
      goal: '',
      workspace: '',
      status: 'intake',
      statusReason: '',
      createdTs: '',
      budget: { ...ZERO },
      goalBrief: null,
      organisationPolicy: null,
      paused: false,
      cancelled: false,
      rateLimit: null,
      rootUnitId: null,
    },
    intake: {
      questions: [],
      questionsSeq: null,
      answers: null,
      notes: '',
      identity: null,
      identitySeq: null,
      analysis: null,
      contract: null,
      structure: null,
      weighing: null,
      plan: null,
      designSeq: null,
      warnings: null,
      decision: null,
    },
    units: {},
    unitOrder: [],
    interfaces: {},
    boards: {},
    s2Messages: [],
    conflicts: {},
    rework: [],
    approvals: {},
    approvalOrder: [],
    signals: [],
    attachments: [],
    policyViolations: [],
    followUps: {},
    followUpOrder: [],
    changeRequests: {},
    changeRequestOrder: [],
    snapshots: [],
    rollbacks: [],
    manifest: null,
    deliverableRuns: {},
    deliverableRunOrder: [],
    failure: null,
    runReportPath: null,
    unfinished: '',
    totals: { spent: { ...ZERO }, calls: 0, failedCalls: 0 },
  }
}

/** One sent file, as `AttachmentsAdded` records it (paths relative to the workspace). */
export interface SentFile {
  path: string
  name: string
  kind: 'image' | 'pdf' | 'text' | 'office' | string
  converted: string[]
  /** For an annotated image: the original's path. */
  annotated_of: string | null
  /** A conversion problem, shown beside the file. */
  note: string
}

/** The files that came with one message. `messageRef` says which: "goal", "intake", "follow-up:<id>", "approval:<id>". */
export interface AttachmentGroup {
  seq: number
  ts: string
  messageRef: string
  files: SentFile[]
}
