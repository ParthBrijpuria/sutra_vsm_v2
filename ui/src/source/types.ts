import type {
  ApprovalDecisionRequest,
  BudgetBundle,
  ControlRequest,
  FollowUpKind,
  HealthStatus,
  NewProjectRequest,
  ProjectSummary,
  Role,
  RunOutput,
  Settings,
} from '@/contracts/types'
import type { SutraEvent } from '@/model/events'

export interface StreamHandlers {
  onEvents: (events: SutraEvent[]) => void
  /** Ephemeral output of a deliverable run (not an event; the full log is kept by the engine). */
  onRunOutput?: (o: RunOutput) => void
  /**
   * One streamed step of a running agent call (docs/vsm-view.md 10, 22–23), not an event. Sent
   * once the server streams steps (an `agent_step` frame on /api/stream); until then never called.
   */
  onAgentStep?: (s: AgentStep) => void
  /** An `observer` frame (docs/observer.md): captions, cards, a summary or the meter changed. */
  onObserver?: (f: ObserverFrame) => void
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
export interface SutraSource extends ObserverApi {
  readonly kind: 'mock' | 'live'
  listProjects(): Promise<ProjectSummary[]>
  /** `attachments`: upload ids from `uploadFile` (docs/attachments.md). */
  createProject(req: NewProjectRequest & WithAttachments): Promise<ProjectSummary>
  /** A URL that serves a workspace file (thumbnails of sent images); null when the source can't. */
  fileUrl(projectId: string, path: string): string | null
  /** Stage one file for a later send (`POST /api/uploads`). `annotates`: the upload this drawing marks up. */
  uploadFile(file: Blob, name: string, opts?: { annotates?: string; onProgress?: (fraction: number) => void }): Promise<UploadResult>
  /** Stream a project's events: the backlog after `afterSeq`, then live ones. Returns an unsubscribe. */
  subscribe(projectId: string, afterSeq: number, handlers: StreamHandlers): () => void

  /** `""` in `answers` means "use the default"; `notes` is the optional "Anything else?" box. */
  answerIntake(projectId: string, answers: string[], notes?: string, attachments?: string[]): Promise<void>
  /** `opts.structure`: the user's edited structure (intake redesign 8); `opts.budget`: a quick fix's raised budget (11). */
  decideDesign(projectId: string, approved: boolean, editNotes?: string, opts?: DesignDecisionOptions): Promise<void>
  sendFollowUp(projectId: string, text: string, budget?: BudgetBundle | null, attachments?: string[]): Promise<{ follow_up_id: string }>
  reclassifyFollowUp(projectId: string, followUpId: string, kind: FollowUpKind): Promise<void>
  editChangeRequest(projectId: string, changeRequestId: string, text: string): Promise<void>
  removeChangeRequest(projectId: string, changeRequestId: string): Promise<void>
  control(projectId: string, req: ControlRequest): Promise<void>
  decideApproval(projectId: string, approvalId: string, req: ApprovalDecisionRequest & WithAttachments): Promise<void>

  diff(projectId: string, from: string, to: string): Promise<string>
  rollback(projectId: string, toCommit: string): Promise<void>
  /** Open a deliverable: a URL to open in the browser, or `opened` when the server opened it in the default app. */
  openDeliverable(projectId: string, index: number): Promise<OpenResult>
  revealDeliverable(projectId: string, index: number): Promise<void>
  /**
   * Open a file in the user's default app. `path` is as shown: relative to the unit's folder when
   * `unitId` is given, else to the workspace root. 409 (with the reason) for files that would run
   * and for paths outside the workspace; 404 if it isn't there.
   */
  openFile(projectId: string, path: string, unitId?: string | null): Promise<void>
  /** Show a file in its folder (Explorer / Finder). Same path rules as `openFile`. */
  revealFile(projectId: string, path: string, unitId?: string | null): Promise<void>
  runDeliverable(projectId: string, index: number): Promise<RunStart>
  stopDeliverableRun(projectId: string, runId: string): Promise<void>
  deliverableRunLog(projectId: string, runId: string): Promise<string>
  transcript(projectId: string, unitId: string): Promise<TranscriptLine[]>
  /** A unit's agent calls, oldest first, optionally of one role (the role panel, docs/vsm-view.md 14). */
  unitCalls(projectId: string, unitId: string, role?: Role): Promise<CallRecord[]>
  /** The steps a call streamed, kept for replay. Order by `index`. */
  callSteps(projectId: string, callId: string): Promise<AgentStep[]>
  /** This call's part of its CLI transcript, normalised: one item per message, tool calls folded to one line. */
  callTranscript(projectId: string, callId: string): Promise<CallTranscript>
  /** What the call was sent: the role's system prompt and the message. Throws (404, with a reason) for calls made before prompts were recorded. */
  callPrompt(projectId: string, callId: string): Promise<CallPrompt>
  /** Re-run a role that gave up (driver_failed). */
  /** Release a held unit with the user's note (non-empty). */
  sendUnitNote(projectId: string, unitId: string, note: string): Promise<void>
  /** Stop a held unit. */
  stopUnit(projectId: string, unitId: string): Promise<void>
  retryUnit(projectId: string, unitId: string, failureSeq: number): Promise<unknown>
  report(projectId: string): Promise<string>

  /** The library of finished work (sutra/library): items matching every word of `q`, newest first without one. */
  library(q?: string): Promise<LibraryList>
  deleteLibraryItem(id: string): Promise<void>
  /** Show an item's files in their folder. */
  revealLibraryItem(id: string): Promise<void>

  getSettings(): Promise<Settings>
  putSettings(settings: Settings): Promise<Settings>
  connectors(): Promise<string[]>
  health(): Promise<HealthStatus>
  /** Packaging (docs/packaging.md, Contracts). Live mode tolerates a server without these routes. */
  appVersion(): Promise<AppVersion | null>
  setupStatus(): Promise<SetupStatus | null>
  updateStatus(): Promise<UpdateStatus | null>
}

export type LibraryKind = 'artifact' | 'method' | 'lesson'
/** `sutra.library.models.Item`; which `data` fields are there depends on the kind. */
export interface LibraryItem {
  id: string
  kind: LibraryKind
  project_id: string
  project_name: string
  title: string
  what: string
  goal: string
  updated_at: string
  /** How many projects reused it, and their names. */
  reused: number
  reused_by: string[]
  data: {
    files?: { path: string; size: number }[]
    skipped?: string[]
    run_command?: string
    serve_command?: string
    scripts?: { path: string; usage: string }[]
    models?: Record<string, string>
    criteria?: { criterion: string; times: number; saw: string; fixed_by: string }[]
    answers?: { question: string; answer: string }[]
  }
}
export interface LibraryList {
  enabled: boolean
  items: LibraryItem[]
}

export interface AppVersion {
  version: string
}
/** Whether the Claude CLI is installed and logged in; `steps` say what to do when not ready. */
export interface SetupStatus {
  claude_installed: boolean
  claude_version: string | null
  logged_in: boolean | null
  ready: boolean
  steps: string[]
}
export interface UpdateStatus {
  current: string
  latest: string | null
  newer: boolean
  release_url: string | null
  upgrade_command: string | null
}

/** The mock source, without importing it (it carries the fixtures, which live mode doesn't need). */
export function isMock(source: SutraSource): source is import('./mock').MockSource {
  return source.kind === 'mock'
}

/** What Run started: the item's run command, or its serve command with the localhost URL it listens on (if known). */
export type RunStart = { runId: string; kind: 'run' | 'serve'; url: string | null }

/** What Open did: a URL for the browser, or the server opened the file in the default app itself. */
export type OpenResult = { url: string | null; opened: boolean }

/** A streamed step of an agent call: one tool call, or the first line of the agent's narration (≤200 chars, secrets masked). */
export interface AgentStep {
  project_id: string
  unit_id: string
  role: Role
  call_id: string
  ts: string
  kind: 'tool' | 'text' | 'result'
  tool?: string | null
  summary: string
  ok?: boolean | null
  /** Position in the call, from 0: orders steps that share a ts. */
  index?: number
  /** Pairs a `result` step with its `tool` step. */
  tool_use_id?: string
}

/** One agent call, as `GET /units/{uid}/calls` gives it (engine.md). Finish fields are null while it runs. */
export interface CallRecord {
  call_id: string
  unit_id: string
  role: Role
  purpose: string
  model: string
  session_id: string
  started_at: string
  finished_at: string | null
  duration_ms: number | null
  turns: number | null
  cost_usd: number | null
  ok: boolean | null
  error: string
  started_seq: number
  finished_seq: number | null
  /** The call's events are the unit's events with started_seq <= seq <= events_to_seq. */
  events_to_seq: number
}

/** One readable transcript item (Runtime's normaliser): a message, or a tool call folded with its result. */
export interface FeedItem {
  role: 'user' | 'assistant' | 'system'
  kind: 'text' | 'tool'
  text: string
  ts: string
  tool?: string
  /** Tools: false when the call failed; absent while no result was seen. */
  ok?: boolean
  /** Tools: the start of the result's output. */
  detail?: string
}

export interface CallTranscript {
  call_id: string
  session_id: string
  /** False when the CLI's transcript isn't on this machine (fake runs, another machine). */
  found: boolean
  items: FeedItem[]
}

export interface CallPrompt {
  call_id: string
  unit_id: string
  role: Role
  system_prompt: string
  system_prompt_hash: string
  message: string
  json_schema: unknown | null
  resume: boolean
  session_id: string
}

/** Extra fields on a design decision (docs/intake-redesign.md 8, 11). */
export interface DesignDecisionOptions {
  structure?: { split: boolean; units: { title: string; goal: string }[] } | null
  budget?: BudgetBundle | null
  /** With approved=true: the plan isn't feasible, and the user goes on anyway. */
  go_on?: boolean
  /** Upload ids sent with the edit notes. */
  attachments?: string[]
  /** With approved=false: redesign without the user's structure (a "let Sutra decide" quick fix). */
  sutra_decides?: boolean
}

/** Any send can carry up to 10 staged uploads. */
export interface WithAttachments {
  attachments?: string[]
}

export type AttachmentKind = 'image' | 'pdf' | 'text' | 'office'

/** `POST /api/uploads`. */
export interface UploadResult {
  upload_id: string
  name: string
  kind: AttachmentKind
  size: number
  /** Office files: the converted files' names (Markdown, CSV). */
  converted: string[]
  /** After an `annotates` upload: the annotated PNG's name. Send the original's id; both go. */
  annotated?: string | null
  /** A conversion problem: shown on the chip, the file still attaches. */
  note?: string
}

// ---------------------------------------------------------------- the observer (docs/observer.md, "API")
export type LaneKind = 'you' | 'system' | 'unit' | 'work'
export interface FlowLane {
  lane_id: string
  kind: LaneKind
  role?: Role | null
  unit_id?: string | null
  title: string
  card: { line?: string | null; stats: Record<string, number | string> }
}
export interface FlowStep {
  step_id: string
  lane_id: string
  kind: 'call' | 'code'
  call_id?: string | null
  role?: Role | null
  unit_id: string | null
  seq_from: number
  seq_to: number
  ts_start: string
  ts_end?: string | null
  title: string
  caption?: string | null
  importance: 'key' | 'detail'
  trouble: 'red' | 'amber' | null
  is_split: boolean
  event_seqs: number[]
}
export interface FlowLink {
  from_step: string
  to_step: string
  kind: string
}
export interface ObserverMeter {
  spent_usd: number
  cap_usd: number
  capped: boolean
}
export interface FlowData {
  level_unit_id: string
  lanes: FlowLane[]
  steps: FlowStep[]
  links: FlowLink[]
  meter: ObserverMeter
  captioned_through_seq: number
  last_seq: number
}
export interface CallSummary {
  call_id: string
  asked: string
  did: string
  decided: string
  produced: string
}
export interface Evidence {
  kind: 'step' | 'event' | 'call' | 'file'
  ref: string
  label: string
}
export interface ObserverMessage {
  role: 'user' | 'assistant'
  text_md: string
  evidence: Evidence[]
  as_of_seq?: number | null
  cost_usd?: number | null
  ts?: string | null
}
/** `run`, or `call:<call_id>`. */
export type ObserverPlace = string
/** A live `observer` frame: captions, cards, a summary or the meter changed after a caption job. */
export interface ObserverFrame {
  kind: 'captions' | 'cards' | 'summary' | 'meter'
  [k: string]: unknown
}

export interface ObserverApi {
  observerFlow(projectId: string, level: string | null): Promise<FlowData>
  callSummary(projectId: string, callId: string): Promise<CallSummary | { pending: true }>
  observerThread(projectId: string, place: ObserverPlace): Promise<ObserverMessage[]>
  /** The answer message; may take a while. Rejects with 409 when the observer is capped. */
  observerAsk(projectId: string, place: ObserverPlace, question: string, selectedStepId?: string | null): Promise<ObserverMessage>
  observerRaiseCap(projectId: string, addUsd: number): Promise<ObserverMeter>
}
