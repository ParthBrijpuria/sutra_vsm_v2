import type {
  ApprovalDecisionRequest,
  BudgetBundle,
  ControlRequest,
  FollowUpKind,
  HealthStatus,
  NewProjectRequest,
  ProjectSummary,
  RunOutput,
  Settings,
} from '@/contracts/types'
import type { SutraEvent } from '@/model/events'

export interface StreamHandlers {
  onEvents: (events: SutraEvent[]) => void
  /** Ephemeral output of a deliverable run (not an event; the full log is kept by the engine). */
  onRunOutput?: (o: RunOutput) => void
  onBacklogDone?: () => void
  onStatus?: (status: 'connecting' | 'open' | 'closed') => void
}

export interface TranscriptLine {
  role?: string
  kind?: string
  text: string
  ts?: string
  [k: string]: unknown
}

/**
 * Everything the UI asks of the engine. `MockSource` implements it over the fixtures;
 * `LiveSource` over REST + WebSocket (sutra/core/api.py).
 */
export interface SutraSource {
  readonly kind: 'mock' | 'live'
  listProjects(): Promise<ProjectSummary[]>
  createProject(req: NewProjectRequest): Promise<ProjectSummary>
  /** Stream a project's events: the backlog after `afterSeq`, then live ones. Returns an unsubscribe. */
  subscribe(projectId: string, afterSeq: number, handlers: StreamHandlers): () => void

  answerIntake(projectId: string, answers: string[]): Promise<void>
  decideDesign(projectId: string, approved: boolean, editNotes?: string): Promise<void>
  sendFollowUp(projectId: string, text: string, budget?: BudgetBundle | null): Promise<{ follow_up_id: string }>
  reclassifyFollowUp(projectId: string, followUpId: string, kind: FollowUpKind): Promise<void>
  editChangeRequest(projectId: string, changeRequestId: string, text: string): Promise<void>
  removeChangeRequest(projectId: string, changeRequestId: string): Promise<void>
  control(projectId: string, req: ControlRequest): Promise<void>
  decideApproval(projectId: string, approvalId: string, req: ApprovalDecisionRequest): Promise<void>

  diff(projectId: string, from: string, to: string): Promise<string>
  rollback(projectId: string, toCommit: string): Promise<void>
  openDeliverable(projectId: string, index: number): Promise<string | null>
  revealDeliverable(projectId: string, index: number): Promise<void>
  runDeliverable(projectId: string, index: number): Promise<RunStart>
  stopDeliverableRun(projectId: string, runId: string): Promise<void>
  deliverableRunLog(projectId: string, runId: string): Promise<string>
  transcript(projectId: string, unitId: string): Promise<TranscriptLine[]>
  /** Re-run a role that gave up (driver_failed). */
  /** Release a held unit with the user's note (non-empty). */
  sendUnitNote(projectId: string, unitId: string, note: string): Promise<void>
  /** Stop a held unit. */
  stopUnit(projectId: string, unitId: string): Promise<void>
  retryUnit(projectId: string, unitId: string, failureSeq: number): Promise<unknown>
  report(projectId: string): Promise<string>

  getSettings(): Promise<Settings>
  putSettings(settings: Settings): Promise<Settings>
  connectors(): Promise<string[]>
  health(): Promise<HealthStatus>
}

/** The mock source, without importing it (it carries the fixtures, which live mode doesn't need). */
export function isMock(source: SutraSource): source is import('./mock').MockSource {
  return source.kind === 'mock'
}

/** What Run started: the item's run command, or its serve command with the localhost URL it listens on (if known). */
export type RunStart = { runId: string; kind: 'run' | 'serve'; url: string | null }
