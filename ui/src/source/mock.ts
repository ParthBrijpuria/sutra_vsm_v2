import type {
  ApprovalDecisionRequest,
  NewProjectRequest,
  ProjectSummary,
  Role,
  Settings,
} from '@/contracts/types'
import { type EventOf, type SutraEvent, parseJsonl } from '@/model/events'
import { MOCK_LIBRARY } from './mock-library'
import type { CallSummary, FlowData, ObserverMessage, ObserverMeter, AgentStep, AttachmentKind, UploadResult, WithAttachments, CallPrompt, CallRecord, CallTranscript, StreamHandlers, SutraSource, TranscriptLine, RunStart } from './types'
import { STEPS_AT_START, mockCallPrompt, mockCallSteps, mockCallTranscript, mockUnitCalls } from './mock-calls'
import { ApiError } from '@/lib/toast'
import { foldEvents } from '@/model/fold'
import { describe } from '@/model/labels'
import { buildFlow } from '@/model/flow-build'
import { DEMO_FIXTURES } from './demo-fixtures'

const raw = import.meta.glob('../../../fixtures/events/*.jsonl', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

/** The fixtures, keyed by name: recorded (small, split, failed) and generated (vsm, short, ask, unchecked, big). */
export const FIXTURES: Record<string, SutraEvent[]> = {
  ...Object.fromEntries(Object.entries(raw).map(([path, text]) => [path.split('/').pop()!.replace('.jsonl', ''), parseJsonl(text)])),
  // Generated: every interaction of the VSM view, and a 50-unit organisation (demo-fixtures.ts).
  ...DEMO_FIXTURES,
}

/** Events the user makes. With "wait for me" on, interactive playback stops before each until the user acts. */
const USER_EVENTS = new Set(['intake_answered', 'design_decided', 'approval_resolved'])

/**
 * The small recording is the hands-on demo: it waits for your intake answer and approvals.
 * The others play through on their own, so a full split graph and a failure are always there to see.
 */
const INTERACTIVE_FIXTURES = new Set(['small'])

const MIN_GAP_MS = 70
const MAX_GAP_MS = 2400

type Listener = () => void

export interface PlaybackInfo {
  projectId: string
  fixture: string
  emitted: number
  total: number
  playing: boolean
  finished: boolean
  waitingFor: SutraEvent['type'] | null
  interactive: boolean
}

/** Plays one recorded event stream, re-sequencing as it goes so synthetic events can be slotted in. */
class Player {
  private idx = 0
  private seq = 0
  private timer: ReturnType<typeof setTimeout> | null = null
  emitted: SutraEvent[] = []
  subscribers = new Set<StreamHandlers>()
  paused = false
  stopped = false
  waitingFor: SutraEvent | null = null
  private replayFrom: number | null = null

  readonly projectId: string
  readonly fixture: string
  /** Stops for the user's answers and approvals. Demo recordings that should play through don't. */
  readonly interactive: boolean
  private recorded: SutraEvent[]
  private source: MockSource

  constructor(projectId: string, fixture: string, recorded: SutraEvent[], source: MockSource, interactive: boolean) {
    this.projectId = projectId
    this.fixture = fixture
    this.recorded = recorded
    this.source = source
    this.interactive = interactive
  }

  get total() {
    return this.recorded.length
  }
  get position() {
    return this.idx
  }
  get finished() {
    return this.idx >= this.recorded.length
  }

  info(): PlaybackInfo {
    return {
      projectId: this.projectId,
      fixture: this.fixture,
      emitted: this.idx,
      total: this.recorded.length,
      playing: !this.paused && !this.stopped && !this.finished && !this.waitingFor,
      finished: this.finished,
      waitingFor: this.waitingFor?.type ?? null,
      interactive: this.interactive,
    }
  }

  start() {
    this.schedule(0)
  }

  emit(e: Omit<SutraEvent, 'seq' | 'project_id'> & Partial<Pick<SutraEvent, 'seq' | 'project_id'>>) {
    const ev = { ...e, seq: ++this.seq, project_id: this.projectId, ts: e.ts ?? new Date().toISOString() } as SutraEvent
    this.emitted.push(ev)
    for (const s of this.subscribers) s.onEvents([ev])
    this.streamSteps(ev)
    this.source.changed()
    return ev
  }

  /** Live steps, like the engine's agent_step frames: a call's first steps when it starts, the rest when it ends. */
  private streamSteps(ev: SutraEvent) {
    if (ev.type !== 'agent_call_started' && ev.type !== 'agent_call_finished') return
    if (![...this.subscribers].some((s) => s.onAgentStep)) return
    const steps = mockCallSteps(this.emitted, ev.call_id)
    const fresh = ev.type === 'agent_call_started' ? steps : steps.slice(STEPS_AT_START)
    for (const step of fresh) for (const s of this.subscribers) s.onAgentStep?.(step)
  }

  private clear() {
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
  }

  schedule(delay?: number) {
    this.clear()
    if (this.paused || this.stopped || this.finished || this.waitingFor) {
      this.source.changed()
      return
    }
    const next = this.recorded[this.idx]
    const prev = this.recorded[this.idx - 1]
    let gap = delay
    if (gap === undefined) {
      const d = prev ? Date.parse(next.ts) - Date.parse(prev.ts) : 0
      gap = Math.min(MAX_GAP_MS, Math.max(MIN_GAP_MS, d)) / this.source.speed
    }
    this.timer = setTimeout(() => this.step(), gap)
  }

  private step() {
    const next = this.recorded[this.idx]
    if (!next) return
    if (USER_EVENTS.has(next.type) && this.interactive && this.source.waitForUser) {
      this.waitingFor = next
      this.source.changed()
      return
    }
    this.advance()
  }

  /** Emit the next recorded event (optionally with overrides) and schedule the one after. */
  advance(override?: Partial<SutraEvent>) {
    const next = this.recorded[this.idx]
    if (!next) return
    this.idx += 1
    this.waitingFor = null
    this.emit({ ...next, ...override, ts: next.ts } as SutraEvent)
    if (this.replayFrom !== null && this.idx >= this.recorded.length) this.replayFrom = null
    this.schedule()
  }

  /** The user acted on what playback was waiting for. */
  resolveWaiting(match: (e: SutraEvent) => boolean, override?: Partial<SutraEvent>): boolean {
    // Also allow acting early: the next user event in the recording matches.
    const target = this.waitingFor ?? this.recorded.slice(this.idx).find((e) => USER_EVENTS.has(e.type))
    if (!target || !match(target)) return false
    if (!this.waitingFor) {
      // Fast-forward to the event the user is answering.
      while (this.recorded[this.idx] && this.recorded[this.idx] !== target) {
        this.idx += 1
        this.emit({ ...this.recorded[this.idx - 1] } as SutraEvent)
      }
    }
    this.advance(override)
    return true
  }

  /** Re-emit a slice of the recording (used for "edit and redesign"). */
  rewindTo(i: number) {
    this.idx = i
    this.replayFrom = i
  }

  indexOf(pred: (e: SutraEvent) => boolean, from = 0) {
    for (let i = from; i < this.recorded.length; i++) if (pred(this.recorded[i])) return i
    return -1
  }

  setPaused(p: boolean) {
    this.paused = p
    this.schedule()
  }

  stop() {
    this.stopped = true
    this.clear()
    this.source.changed()
  }

  skipToEnd() {
    this.clear()
    const batch: SutraEvent[] = []
    while (this.idx < this.recorded.length) {
      const e = { ...this.recorded[this.idx], seq: ++this.seq, project_id: this.projectId } as SutraEvent
      this.idx += 1
      this.emitted.push(e)
      batch.push(e)
    }
    this.waitingFor = null
    for (const s of this.subscribers) s.onEvents(batch)
    this.source.changed()
  }

  dispose() {
    this.clear()
    this.subscribers.clear()
  }
}

function retarget(events: SutraEvent[], projectId: string, req?: Partial<NewProjectRequest>): SutraEvent[] {
  return events.map((e) => {
    const out = { ...e, project_id: projectId } as SutraEvent
    if (out.type === 'project_created' && req) {
      return {
        ...out,
        name: req.name ?? out.name,
        goal: req.goal ?? out.goal,
        workspace: req.workspace ?? out.workspace,
        budget: req.budget ?? out.budget,
        goal_brief: req.goal_brief ?? out.goal_brief,
      }
    }
    return out
  })
}

const DEFAULT_SETTINGS: Settings = {
  models: { s5: 'opus', s4: 'opus', s3: 'sonnet', 's3*': 'sonnet', leaf: 'sonnet', s2: 'haiku' },
  max_depth: 3,
  max_concurrent_calls: 4,
  reserve_fraction: 0.15,
  thresholds: { low_budget_fraction: 0.1, repeated_audit_failures: 3 },
  organisation_policy: {
    kind: 'organisation',
    rules: [],
    forbidden: [],
    allowed_connectors: [],
    outbound_requires_approval: true,
    scope: '',
  },
  question_budget: { cost_usd: 0.5, turns: 20, seconds: 300 },
  call_retries: 2,
  improve_rounds: 2,
  parent_check: 'full',
  limit_reports: 3,
}

/** Files the server won't open in the default app, because opening them would run them. */
const WOULD_RUN = /\.(sh|bash|bat|cmd|ps1|exe|msi|com|scr|vbs|js|mjs|py|command|app|jar)$/i

/** The server's path rules and words (sutra/api/app.py). */
function checkPath(path: string) {
  if (!path.trim()) throw new ApiError(422, 'the path is empty', 'POST files')
  const parts = path.split(/[\\/]/)
  if (/^([a-z]:|[\\/])/i.test(path) || parts.includes('..')) throw new ApiError(409, 'the file is outside the workspace', 'POST files')
  if (parts[0] === '.sutra') throw new ApiError(409, "the file is in Sutra's own files (.sutra), which can't be opened", 'POST files')
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/**
 * Plays the recorded fixtures as if they were live projects. Playback stops before each
 * event the user makes (answers, approvals) until the user acts, unless "wait for me" is off.
 */
export class MockSource implements SutraSource {
  readonly kind = 'mock' as const
  speed = 2
  waitForUser = true
  private players = new Map<string, Player>()
  private listeners = new Set<Listener>()
  private settings: Settings = structuredClone(DEFAULT_SETTINGS)
  private counter = 0
  private autostart: boolean

  constructor(opts: { autostart?: boolean; speed?: number } = {}) {
    this.autostart = opts.autostart ?? true
    if (opts.speed) this.speed = opts.speed
    for (const [name, events] of Object.entries(FIXTURES)) {
      const id = events[0]?.project_id ?? `p-${name}`
      this.players.set(id, new Player(id, name, events, this, INTERACTIVE_FIXTURES.has(name)))
    }
    if (this.autostart) for (const p of this.players.values()) p.start()
  }

  // ---------------------------------------------------------------- playback controls (mock only)
  onChange(l: Listener) {
    this.listeners.add(l)
    return () => this.listeners.delete(l)
  }
  changed() {
    for (const l of this.listeners) l()
  }
  playback(projectId: string): PlaybackInfo | null {
    return this.players.get(projectId)?.info() ?? null
  }
  setSpeed(speed: number) {
    this.speed = speed
    for (const p of this.players.values()) p.schedule()
    this.changed()
  }
  setWaitForUser(v: boolean) {
    this.waitForUser = v
    if (!v) {
      for (const p of this.players.values()) {
        if (p.waitingFor) p.advance()
      }
    }
    this.changed()
  }
  skipToEnd(projectId: string) {
    this.players.get(projectId)?.skipToEnd()
  }
  /** Start a project's recording again from the beginning. Subscribers get a fresh stream. */
  restart(projectId: string) {
    const old = this.players.get(projectId)
    if (!old) return
    const recorded = FIXTURES[old.fixture]
    const p = new Player(projectId, old.fixture, retarget(recorded, projectId), this, old.interactive)
    for (const s of old.subscribers) p.subscribers.add(s)
    old.dispose()
    this.players.set(projectId, p)
    p.start()
    this.changed()
  }

  // ---------------------------------------------------------------- SutraSource
  async listProjects(): Promise<ProjectSummary[]> {
    return [...this.players.values()].map((p) => {
      const created = p.emitted.find((e) => e.type === 'project_created') as EventOf<'project_created'> | undefined
      const first = FIXTURES[p.fixture][0] as EventOf<'project_created'>
      return {
        id: p.projectId,
        name: created?.name ?? first.name,
        goal: created?.goal ?? first.goal,
        workspace: created?.workspace ?? first.workspace,
        status: 'intake',
        needs_approval: 0,
        created_at: first.ts,
        last_event_seq: p.emitted.length,
      }
    })
  }

  async createProject(req: NewProjectRequest & WithAttachments): Promise<ProjectSummary> {
    const id = `p-new-${++this.counter}`
    // A new project replays the split recording under the user's goal, so intake is interactive.
    const p = new Player(id, 'split', retarget(FIXTURES.split, id, req), this, true)
    this.players.set(id, p)
    p.start()
    this.attach(p, 'goal', req.attachments)
    this.changed()
    return {
      id,
      name: req.name,
      goal: req.goal,
      workspace: req.workspace,
      status: 'intake',
      needs_approval: 0,
      created_at: new Date().toISOString(),
      last_event_seq: 0,
    }
  }

  subscribe(projectId: string, afterSeq: number, h: StreamHandlers) {
    const p = this.players.get(projectId)
    if (!p) {
      h.onBacklogDone?.()
      return () => {}
    }
    h.onStatus?.('open')
    const backlog = p.emitted.filter((e) => e.seq > afterSeq)
    if (backlog.length) h.onEvents(backlog)
    h.onBacklogDone?.()
    p.subscribers.add(h)
    return () => {
      this.players.get(projectId)?.subscribers.delete(h)
    }
  }

  private player(projectId: string) {
    const p = this.players.get(projectId)
    if (!p) throw new Error(`Unknown project ${projectId}`)
    return p
  }

  async answerIntake(projectId: string, answers: string[], notes = '', attachments?: string[]) {
    this.attach(this.player(projectId), 'intake', attachments)
    this.player(projectId).resolveWaiting((e) => e.type === 'intake_answered', { answers, ...(notes ? { notes } : {}) } as Partial<SutraEvent>)
  }

  async decideDesign(projectId: string, approved: boolean, editNotes = '', opts?: { sutra_decides?: boolean; attachments?: string[] }) {
    // "Let Sutra decide" is a redesign, not a cancel.
    if (!approved && opts?.sutra_decides && !editNotes) editNotes = 'Let Sutra decide the structure'
    const p = this.player(projectId)
    const designApproval = p.waitingFor?.type === 'approval_resolved' ? p.waitingFor.approval_id : null
    if (designApproval) this.attach(p, `approval:${designApproval}`, opts?.attachments)
    const isDesignStep = (e: SutraEvent) =>
      e.type === 'design_decided' || (e.type === 'approval_resolved' && e.approval_id.includes('design'))
    if (approved) {
      // Resolve the design approval (if any) and the decision itself.
      while (p.waitingFor || p.indexOf(isDesignStep, p.position) >= 0) {
        const ok = p.resolveWaiting(isDesignStep)
        if (!ok) break
        if (p.emitted[p.emitted.length - 1]?.type === 'design_decided') break
      }
      return
    }
    // Edit and redesign, or cancel.
    const pending = p.waitingFor
    if (pending?.type === 'approval_resolved') {
      p.emit({ ...pending, approved: false, choice: editNotes ? 'edit' : 'cancel' } as SutraEvent)
    }
    p.emit({ type: 'design_decided', unit_id: pending?.unit_id ?? null, approved: false, edit_notes: editNotes } as SutraEvent)
    if (!editNotes) {
      p.emit({ type: 'project_cancelled', unit_id: null } as SutraEvent)
      p.stop()
      return
    }
    // Replay the identity and design steps so the user sees a "new" proposal.
    const from = p.indexOf((e) => e.type === 'identity_proposed')
    if (from >= 0) {
      p.waitingFor = null
      p.rewindTo(from)
      p.schedule(600 / this.speed)
    }
  }

  async sendFollowUp(projectId: string, text: string, _budget?: unknown, attachments?: string[]) {
    const p = this.player(projectId)
    const id = `f-mock-${++this.counter}`
    this.attach(p, `follow-up:${id}`, attachments)
    p.emit({ type: 'follow_up_received', unit_id: null, follow_up_id: id, text } as SutraEvent)
    void (async () => {
      await sleep(900)
      const question = /\?\s*$/.test(text) || /^(why|what|how|when|where|who|which|is|are|does|do|can)\b/i.test(text)
      p.emit({
        type: 'follow_up_classified',
        unit_id: null,
        follow_up_id: id,
        classification: {
          kind: question ? 'question' : 'change_request',
          reason: question ? 'Asks about the project' : 'Asks for new or changed work',
          identity_change: false,
        },
      } as SutraEvent)
      await sleep(900)
      if (question) {
        p.emit({
          type: 'question_answered',
          unit_id: null,
          follow_up_id: id,
          answer: 'This is the mock event source, so there is no engine to answer from the project history yet.',
        } as SutraEvent)
      } else {
        const changeRequestId = `cr-mock-${id.slice('f-mock-'.length)}`
        const queued = p.emitted.filter((e) => e.type === 'change_request_queued').length
        p.emit({
          type: 'change_request_queued',
          unit_id: null,
          change_request_id: changeRequestId,
          follow_up_id: id,
          text,
          position: queued + 1,
        } as SutraEvent)
        await this.applyChange(p, changeRequestId, text)
      }
    })()
    return { follow_up_id: id }
  }

  /** While the project runs a change starts at once: the two newest units that work get it. */
  private async applyChange(p: Player, changeRequestId: string, text: string) {
    const status = p.emitted.filter((e) => e.type === 'project_status_changed').at(-1)
    if (status?.type !== 'project_status_changed' || status.status !== 'running') return
    p.emit({ type: 'change_request_started', unit_id: null, change_request_id: changeRequestId } as SutraEvent)
    await sleep(1500)
    const units = p.emitted.filter((e) => e.type === 'unit_created' && e.parent_id)
    for (const u of units.slice(-2)) {
      const route = { at_unit_id: (u as { parent_id: string }).parent_id, to_existing_child: u.unit_id, new_child: null, reason: text }
      p.emit({ type: 'change_routed', unit_id: null, change_request_id: changeRequestId, route } as unknown as SutraEvent)
    }
  }

  async reclassifyFollowUp(projectId: string, followUpId: string, kind: 'question' | 'change_request') {
    this.player(projectId).emit({
      type: 'follow_up_classified',
      unit_id: null,
      follow_up_id: followUpId,
      classification: { kind, reason: 'Changed by you', identity_change: false },
      overridden_by_user: true,
    } as SutraEvent)
  }

  async editChangeRequest(projectId: string, changeRequestId: string, text: string) {
    this.player(projectId).emit({ type: 'change_request_edited', unit_id: null, change_request_id: changeRequestId, text } as SutraEvent)
  }
  async removeChangeRequest(projectId: string, changeRequestId: string) {
    this.player(projectId).emit({ type: 'change_request_withdrawn', unit_id: null, change_request_id: changeRequestId } as SutraEvent)
  }

  async control(projectId: string, req: { action: 'pause' | 'resume' | 'cancel'; unit_id?: string | null }) {
    const p = this.player(projectId)
    const unit_id = req.unit_id ?? null
    if (req.action === 'pause') {
      p.emit({ type: 'project_paused', unit_id } as SutraEvent)
      if (!unit_id) p.setPaused(true)
    } else if (req.action === 'resume') {
      p.emit({ type: 'project_resumed', unit_id } as SutraEvent)
      if (!unit_id) p.setPaused(false)
    } else {
      p.emit({ type: 'project_cancelled', unit_id } as SutraEvent)
      if (!unit_id) p.stop()
    }
  }

  /** Staged uploads, like the server's `~/.sutra/uploads/`, with their bytes for thumbnails. */
  readonly uploads = new Map<string, UploadResult & { blob: Blob; annotatedBlob?: Blob }>()
  /** Sent files' bytes by workspace path (the mock's `files/raw`). */
  private sentFiles = new Map<string, string>()

  fileUrl(_projectId: string, path: string) {
    return this.sentFiles.get(path) ?? null
  }

  async uploadFile(file: Blob, name: string, opts?: { annotates?: string; onProgress?: (fraction: number) => void }): Promise<UploadResult> {
    const ext = name.toLowerCase().split('.').pop() ?? ''
    if (/^(exe|dll|bin|zip|dmg|iso|mp4|mov)$/.test(ext)) throw new ApiError(415, `Sutra can't read .${ext} files`, 'POST /uploads')
    if (file.size > 20 * 1024 * 1024) throw new ApiError(413, 'the file is over 20 MB', 'POST /uploads')
    // A visible but short upload.
    for (let i = 1; i <= 5; i++) {
      await sleep(Math.min(120, 20 + file.size / 50000))
      opts?.onProgress?.(i / 5)
    }
    if (opts?.annotates) {
      const orig = this.uploads.get(opts.annotates)
      if (!orig) throw new ApiError(404, 'unknown upload to annotate', 'POST /uploads')
      orig.annotated = `${orig.name.replace(/\.[^.]+$/, '')}.annotated.png`
      orig.annotatedBlob = file
      return orig
    }
    const kind: AttachmentKind = /^(png|jpe?g|webp|gif)$/.test(ext) ? 'image' : ext === 'pdf' ? 'pdf' : /^(docx|xlsx|pptx)$/.test(ext) ? 'office' : 'text'
    const stem = name.replace(/\.[^.]+$/, '')
    const converted = kind !== 'office' ? [] : ext === 'xlsx' ? [`${stem}.Sheet1.csv`] : [`${stem}.md`]
    const r = { upload_id: `up-${++this.counter}`, name, kind, size: file.size, converted, annotated: null, note: '', blob: file }
    this.uploads.set(r.upload_id, r)
    return r
  }

  /** Like the engine on send: copy into `inputs/<time>/` and record one `attachments_added` event. */
  private attach(p: Player, messageRef: string, ids?: string[]) {
    if (!ids?.length) return
    const stamp = new Date().toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '-')
    const dir = `inputs/${stamp}`
    const files: { path: string; name: string; kind: string; converted: string[]; annotated_of: string | null; note: string }[] = []
    for (const id of ids) {
      const u = this.uploads.get(id)
      if (!u) continue
      const path = `${dir}/${u.name}`
      this.sentFiles.set(path, URL.createObjectURL(u.blob))
      files.push({ path, name: u.name, kind: u.kind, converted: u.converted.map((c) => `${dir}/${c}`), annotated_of: null, note: u.note ?? '' })
      if (u.annotated && u.annotatedBlob) {
        const apath = `${dir}/${u.annotated}`
        this.sentFiles.set(apath, URL.createObjectURL(u.annotatedBlob))
        files.push({ path: apath, name: u.annotated, kind: 'image', converted: [], annotated_of: path, note: '' })
      }
      this.uploads.delete(id)
    }
    p.emit({ type: 'attachments_added', unit_id: null, message_ref: messageRef, files } as unknown as SutraEvent)
  }

  async decideApproval(projectId: string, approvalId: string, req: ApprovalDecisionRequest & WithAttachments) {
    const p = this.player(projectId)
    this.attach(p, `approval:${approvalId}`, req.attachments)
    const ok = p.resolveWaiting(
      (e) => e.type === 'approval_resolved' && e.approval_id === approvalId,
      { approved: req.approved, scope: req.scope ?? null, choice: req.choice ?? '', note: req.note ?? '' } as Partial<SutraEvent>,
    )
    if (!ok) {
      p.emit({
        type: 'approval_resolved',
        unit_id: null,
        approval_id: approvalId,
        approved: req.approved,
        scope: req.scope ?? null,
        choice: req.choice ?? '',
        note: req.note ?? '',
      } as SutraEvent)
    }
  }

  async diff(_projectId: string, from: string, to: string) {
    return [
      `diff --git a/output/app/src/theme.ts b/output/app/src/theme.ts`,
      `index ${from}..${to} 100644`,
      `--- a/output/app/src/theme.ts`,
      `+++ b/output/app/src/theme.ts`,
      `@@ -1,6 +1,14 @@`,
      ` export const theme = {`,
      `-  mode: 'light',`,
      `+  mode: prefersDark() ? 'dark' : 'light',`,
      ` }`,
      `+`,
      `+export function prefersDark() {`,
      `+  return window.matchMedia('(prefers-color-scheme: dark)').matches`,
      `+}`,
      `diff --git a/output/app/src/export.ts b/output/app/src/export.ts`,
      `new file mode 100644`,
      `--- /dev/null`,
      `+++ b/output/app/src/export.ts`,
      `@@ -0,0 +1,5 @@`,
      `+export function toCsv(rows: string[][]) {`,
      `+  return rows.map((r) => r.map(quote).join(',')).join('\\n')`,
      `+}`,
      `+const quote = (s: string) => (/[",\\n]/.test(s) ? \`"\${s.replace(/"/g, '""')}"\` : s)`,
    ].join('\n')
  }

  async rollback(projectId: string, toCommit: string) {
    this.player(projectId).emit({ type: 'workspace_rolled_back', unit_id: null, to_commit: toCommit } as SutraEvent)
  }

  /** Every file and deliverable Open / Show in folder, in order (tests read these; nothing is opened). */
  readonly fileCalls: { action: 'open' | 'reveal' | 'open-deliverable' | 'reveal-deliverable'; projectId: string; path?: string; unitId?: string | null; index?: number }[] = []

  /** Like the server: a web item opens in the browser; anything else in the default app. */
  async openDeliverable(projectId: string, index: number) {
    this.fileCalls.push({ action: 'open-deliverable', projectId, index })
    const item = this.manifestItem(projectId, index)
    const web = item?.type === 'web_app' || item?.type === 'static_site'
    return web ? { url: 'http://127.0.0.1:5173', opened: false } : { url: null, opened: true }
  }
  async revealDeliverable(projectId: string, index: number) {
    this.fileCalls.push({ action: 'reveal-deliverable', projectId, index })
  }
  /** Mirrors the server's rules: refuses paths outside the workspace and files that would run (409), records the rest. */
  async openFile(projectId: string, path: string, unitId?: string | null) {
    checkPath(path)
    if (WOULD_RUN.test(path)) throw new ApiError(409, 'this file would run, not open; use Show in folder or Run', 'POST files/open')
    this.fileCalls.push({ action: 'open', projectId, path, unitId: unitId ?? null })
  }
  async revealFile(projectId: string, path: string, unitId?: string | null) {
    checkPath(path)
    this.fileCalls.push({ action: 'reveal', projectId, path, unitId: unitId ?? null })
  }
  private manifestItem(projectId: string, index: number) {
    const manifest = [...this.player(projectId).emitted].reverse().find((e) => e.type === 'deliverable_manifest_written') as
      | EventOf<'deliverable_manifest_written'>
      | undefined
    return manifest?.manifest.items[index]
  }
  private runs = new Map<string, { timers: ReturnType<typeof setTimeout>[]; log: string[]; player: Player }>()

  /** Simulate a deliverable run: a started event, output frames, then a finished event. */
  async runDeliverable(projectId: string, index: number) {
    const p = this.player(projectId)
    const manifest = [...p.emitted].reverse().find((e) => e.type === 'deliverable_manifest_written') as
      | EventOf<'deliverable_manifest_written'>
      | undefined
    const item = manifest?.manifest.items[index]
    const command = item?.run_command || item?.serve_command || `open ${item?.entry_point ?? ''}`
    const runId = `run-${++this.counter}`
    p.emit({ type: 'deliverable_run_started', unit_id: null, run_id: runId, index, command } as SutraEvent)
    const lines: [number, 'stdout' | 'stderr', string][] = [
      [300, 'stdout', `$ ${command}`],
      ...(item?.setup_steps ?? []).map((s, i) => [500 + i * 400, 'stdout', `> ${s}`] as [number, 'stdout', string]),
      [1200, 'stdout', 'added 214 packages in 3s'],
      [1700, 'stderr', 'npm warn deprecated inflight@1.0.6'],
      [2300, 'stdout', ''],
      [2400, 'stdout', '  VITE ready in 412 ms'],
      [2600, 'stdout', '  ➜  Local:   http://127.0.0.1:5173/'],
    ]
    const run = { timers: [] as ReturnType<typeof setTimeout>[], log: [] as string[], player: p }
    this.runs.set(runId, run)
    for (const [at, stream, text] of lines) {
      run.timers.push(
        setTimeout(() => {
          run.log.push(text)
          for (const s of p.subscribers) s.onRunOutput?.({ run_id: runId, stream, text: text + '\n' })
        }, at),
      )
    }
    // A script finishes on its own; a server keeps running until stopped.
    if (item && item.type !== 'web_app' && item.type !== 'static_site') {
      run.timers.push(setTimeout(() => this.finishRun(runId, 0), 3200))
    }
    const serve = !item?.run_command && !!item?.serve_command
    return { runId, kind: serve ? 'serve' : 'run', url: serve ? 'http://127.0.0.1:5173/' : null } satisfies RunStart
  }

  private finishRun(runId: string, exitCode: number | null) {
    const run = this.runs.get(runId)
    if (!run) return
    run.timers.forEach(clearTimeout)
    run.player.emit({ type: 'deliverable_run_finished', unit_id: null, run_id: runId, exit_code: exitCode, log_path: `.sutra/runs/${runId}.log` } as SutraEvent)
    this.runs.delete(runId)
  }

  async stopDeliverableRun(_projectId: string, runId: string) {
    this.finishRun(runId, null)
  }

  async deliverableRunLog(_projectId: string, runId: string) {
    return this.runs.get(runId)?.log.join('\n') ?? '(The mock source keeps logs only while a run is going.)'
  }

  async retryUnit(projectId: string, unitId: string, failureSeq: number) {
    const p = this.player(projectId)
    const f = p.emitted.find((e) => e.seq === failureSeq && e.type === 'driver_failed') as EventOf<'driver_failed'> | undefined
    if (!f) throw new Error(`No failure ${failureSeq} to retry`)
    p.emit({ type: 'driver_retried', unit_id: unitId, role: f.role, failure_seq: failureSeq, ts: new Date().toISOString() } as SutraEvent)
  }

  /** Mirrors the API (routes pending in Engine): only a held unit takes a note or a stop. */
  private releaseHeld(projectId: string, unitId: string, release: { by: 'note' | 'stop'; note?: string }) {
    const p = this.player(projectId)
    const last = [...p.emitted].reverse().find((e) => e.unit_id === unitId && (e.type === 'unit_held' || e.type === 'unit_released'))
    if (last?.type !== 'unit_held') throw new Error(`${unitId} isn't waiting for a note`)
    p.emit({ type: 'unit_released', unit_id: unitId, note: '', ...release, ts: new Date().toISOString() } as SutraEvent)
  }

  async sendUnitNote(projectId: string, unitId: string, note: string) {
    if (!note.trim()) throw new Error('The note is empty')
    this.releaseHeld(projectId, unitId, { by: 'note', note: note.trim() })
  }

  async stopUnit(projectId: string, unitId: string) {
    this.releaseHeld(projectId, unitId, { by: 'stop' })
  }

  async transcript(projectId: string, unitId: string): Promise<TranscriptLine[]> {
    const p = this.player(projectId)
    const lines: TranscriptLine[] = []
    for (const e of p.emitted) {
      if (e.unit_id !== unitId) continue
      if (e.type === 'agent_call_started')
        lines.push({ role: e.role, kind: 'start', ts: e.ts, text: `claude -p --model ${e.model} --resume ${e.session_id}  # ${e.purpose}` })
      if (e.type === 'agent_call_finished')
        lines.push({
          role: e.role,
          kind: e.ok ? 'result' : 'error',
          ts: e.ts,
          text: e.ok
            ? `ok · ${e.turns} turns · $${e.cost_usd.toFixed(3)} · ${(e.duration_ms / 1000).toFixed(1)}s`
            : `error: ${e.error}`,
        })
      if (e.type === 'progress_reported') lines.push({ role: 'leaf', kind: 'tool', ts: e.ts, text: `report_progress("${e.text}")` })
      if (e.type === 'deliverable_submitted')
        lines.push({ role: 'leaf', kind: 'tool', ts: e.ts, text: `submit_deliverable("${e.summary}")` })
    }
    return lines
  }

  async unitCalls(projectId: string, unitId: string, role?: Role): Promise<CallRecord[]> {
    return mockUnitCalls(this.player(projectId).emitted, unitId, role)
  }

  async callSteps(projectId: string, callId: string): Promise<AgentStep[]> {
    const steps = mockCallSteps(this.player(projectId).emitted, callId)
    if (!steps.length && !this.hasCall(projectId, callId)) throw new ApiError(404, `unknown call ${callId}`, 'GET steps')
    return steps
  }

  async callTranscript(projectId: string, callId: string): Promise<CallTranscript> {
    const t = mockCallTranscript(this.player(projectId).emitted, callId)
    if (!t) throw new ApiError(404, `unknown call ${callId}`, 'GET transcript')
    return t
  }

  async callPrompt(projectId: string, callId: string): Promise<CallPrompt> {
    const p = mockCallPrompt(this.player(projectId).emitted, callId)
    if (!p) throw new ApiError(404, `unknown call ${callId}`, 'GET prompt')
    return p
  }

  private hasCall(projectId: string, callId: string) {
    return this.player(projectId).emitted.some((e) => e.type === 'agent_call_started' && e.call_id === callId)
  }

  async report(projectId: string) {
    const p = this.player(projectId)
    const created = p.emitted.find((e) => e.type === 'project_created') as EventOf<'project_created'> | undefined
    return `# Run report\n\n${created?.goal ?? ''}\n\n(The mock source builds this view from events; the engine writes the full report.)`
  }

  // ---------------------------------------------------------------- observer (docs/observer.md), built from the events
  private obsMeter = new Map<string, ObserverMeter>()
  private obsThreads = new Map<string, ObserverMessage[]>()
  private meterOf(projectId: string): ObserverMeter {
    let m = this.obsMeter.get(projectId)
    if (!m) this.obsMeter.set(projectId, (m = { spent_usd: 0, cap_usd: 1, capped: false }))
    return m
  }
  /** Scripts: spend observer money, e.g. to see the capped state. */
  observerSpend(projectId: string, usd: number) {
    const m = this.meterOf(projectId)
    m.spent_usd = Math.min(m.cap_usd, m.spent_usd + usd)
    m.capped = m.spent_usd >= m.cap_usd
  }
  private flowOf(projectId: string, level: string | null): FlowData {
    const events = this.player(projectId).emitted
    const f = buildFlow(events, foldEvents(events, projectId), level)
    const m = this.meterOf(projectId)
    const spent = Math.min(m.cap_usd, f.meter.spent_usd + m.spent_usd)
    f.meter = { spent_usd: +spent.toFixed(3), cap_usd: m.cap_usd, capped: m.capped || spent >= m.cap_usd }
    if (f.meter.capped) for (const st of f.steps) if (st.kind === 'call' && st.seq_from > (events.length * 2) / 3) st.caption = null
    return f
  }
  async observerFlow(projectId: string, level: string | null) {
    await sleep(120)
    return this.flowOf(projectId, level)
  }
  async callSummary(projectId: string, callId: string): Promise<CallSummary | { pending: true }> {
    const events = this.player(projectId).emitted
    const start = events.find((e) => e.type === 'agent_call_started' && e.call_id === callId) as EventOf<'agent_call_started'> | undefined
    if (!start) throw new ApiError(404, `unknown call ${callId}`, 'GET summary')
    const end = events.find((e) => e.type === 'agent_call_finished' && e.call_id === callId)
    if (!end) return { pending: true }
    const s = foldEvents(events, projectId)
    const inside = events.filter((e) => e.seq > start.seq && e.seq < end.seq && e.unit_id === start.unit_id && !['budget_consumed', 'check_recorded'].includes(e.type))
    const lines = inside.map((e) => describe(e, s)).filter((d) => !d.quiet).map((d) => d.text)
    const files = inside.flatMap((e) => (e.type === 'deliverable_submitted' ? e.paths : []))
    const unit = s.units[start.unit_id ?? '']?.title ?? 'the project'
    return {
      call_id: callId,
      asked: `${unit} asked its ${start.role === 'leaf' ? 'worker' : start.role.toUpperCase()} to handle "${start.purpose}".`,
      did: lines.length ? lines.slice(0, 2).join('; ') + '.' : 'Worked through the request without visible events.',
      decided: lines.length > 2 ? lines.slice(2, 4).join('; ') + '.' : 'No separate decision recorded.',
      produced: files.length ? files.map((f) => `\`${f}\``).join(', ') : 'No files.',
    }
  }
  async observerThread(projectId: string, place: string) {
    return structuredClone(this.obsThreads.get(`${projectId}|${place}`) ?? [])
  }
  async observerAsk(projectId: string, place: string, question: string, selected?: string | null): Promise<ObserverMessage> {
    const m = this.meterOf(projectId)
    if (m.capped) throw new ApiError(409, 'The observer reached its $1.00 cap. Raise the cap to ask more.', 'POST threads')
    const key = `${projectId}|${place}`
    const thread = this.obsThreads.get(key) ?? []
    thread.push({ role: 'user', text_md: question, evidence: [], ts: new Date().toISOString() })
    this.obsThreads.set(key, thread)
    await sleep(1400)
    const f = this.flowOf(projectId, null)
    const callId = place.startsWith('call:') ? place.slice(5) : null
    const focus = callId ? f.steps.filter((x) => x.call_id === callId) : f.steps.filter((x) => x.trouble || x.step_id === selected).slice(0, 3)
    const cited = focus.length ? focus : f.steps.filter((x) => x.importance === 'key').slice(-2)
    const asOf = f.last_seq
    const answer: ObserverMessage = cited.length
      ? {
          role: 'assistant',
          text_md: `From the log, as of step ${asOf}:\n\n${cited.map((x) => `- ${x.caption ?? x.title} (${x.lane_id.replace('unit:', '')})`).join('\n')}\n\nThat is what the log shows; anything beyond it would be a guess.`,
          evidence: cited.map((x) => ({ kind: 'step' as const, ref: x.step_id, label: (x.caption ?? x.title).slice(0, 48) })),
          as_of_seq: asOf,
          cost_usd: 0.03,
          ts: new Date().toISOString(),
        }
      : { role: 'assistant', text_md: "I can't find that in the log.", evidence: [], as_of_seq: asOf, cost_usd: 0.01, ts: new Date().toISOString() }
    m.spent_usd = +(m.spent_usd + (answer.cost_usd ?? 0)).toFixed(3)
    thread.push(answer)
    return structuredClone(answer)
  }
  async observerRaiseCap(projectId: string, addUsd: number) {
    const m = this.meterOf(projectId)
    m.cap_usd += addUsd
    m.capped = m.spent_usd >= m.cap_usd
    return { ...this.flowOf(projectId, null).meter }
  }

  private libraryItems = structuredClone(MOCK_LIBRARY)
  async library(q = '') {
    const terms = q.toLowerCase().split(/\s+/).filter(Boolean)
    const items = this.libraryItems.filter((i) => terms.every((t) => `${i.title} ${i.what} ${i.goal} ${i.project_name}`.toLowerCase().includes(t)))
    return { enabled: (this.settings as Settings & { library_enabled?: boolean }).library_enabled ?? true, items: structuredClone(items) }
  }
  async deleteLibraryItem(id: string) {
    this.libraryItems = this.libraryItems.filter((i) => i.id !== id)
  }
  async revealLibraryItem() {}

  async getSettings() {
    return structuredClone(this.settings)
  }
  async putSettings(s: Settings) {
    this.settings = structuredClone(s)
    return structuredClone(s)
  }
  async connectors() {
    return ['claude.ai Gmail', 'claude.ai Google Calendar', 'claude.ai Google Drive', 'claude.ai Slack', 'claude.ai Notion']
  }
  async health() {
    return { claude_cli_found: true, claude_cli_version: '2.1.346 (mock)', logged_in: true, detail: '' }
  }
  // Packaging states for screenshots: ?setup=missing|logout and ?update=newer.
  async appVersion() {
    return { version: '0.1.0' }
  }
  async setupStatus() {
    const q = new URLSearchParams(location.search).get('setup')
    if (q === 'missing')
      return {
        claude_installed: false,
        claude_version: null,
        logged_in: null,
        ready: false,
        steps: ['Install Claude Code: `npm install -g @anthropic-ai/claude-code`', 'Log in: run `claude` in a terminal and follow the sign-in steps', 'Come back here and press Check again'],
      }
    if (q === 'logout')
      return { claude_installed: true, claude_version: '2.1.346', logged_in: false, ready: false, steps: ['Log in: run `claude` in a terminal and follow the sign-in steps'] }
    return { claude_installed: true, claude_version: '2.1.346 (mock)', logged_in: true, ready: true, steps: [] }
  }
  async updateStatus() {
    const newer = new URLSearchParams(location.search).get('update') === 'newer'
    return {
      current: '0.1.0',
      latest: newer ? '0.2.0' : '0.1.0',
      newer,
      release_url: newer ? 'https://github.com/sankalpasawa/sutra/releases/tag/sutra-vsm-v0.2.0' : null,
      upgrade_command: newer ? 'irm https://raw.githubusercontent.com/sankalpasawa/sutra/main/sutra-vsm/install.ps1 | iex' : null,
    }
  }
}
