import { useMemo, useSyncExternalStore } from 'react'
import { projectTitle } from '@/lib/format'
import type { ProjectStatus, ProjectSummary } from '@/contracts/types'
import { EVENT_SOURCE } from '@/config'
import type { SutraEvent } from '@/model/events'
import { Replayer } from '@/model/replayer'
import type { SutraState } from '@/model/state'
import { LiveSource } from '@/source/live'
import { isMock, type AgentStep, type SutraSource } from '@/source/types'

const STEPS_PER_CALL = 200
import { withToasts } from '@/source/with-toasts'

export interface ProjectEntry {
  id: string
  replayer: Replayer
  /** Bumped on every new event. */
  version: number
  /** Number of events shown, or null to follow the live head. */
  cursor: number | null
  backlogDone: boolean
  connection: 'connecting' | 'open' | 'closed'
  /** When the last event arrived here (wall clock), for "last activity 12s ago". */
  receivedAt: number | null
  unsubscribe: (() => void) | null
}

type Listener = () => void

export class SutraStore {
  version = 0
  projects: Record<string, ProjectEntry> = {}
  summaries: Record<string, ProjectSummary> = {}
  /** Live output of deliverable runs, by run id. Ephemeral: not part of the event log. */
  runOutput: Record<string, { stream: 'stdout' | 'stderr'; text: string }[]> = {}
  /** Streamed steps of agent calls, by call id (newest last). Not part of the event log. */
  steps: Record<string, AgentStep[]> = {}
  /** Bumped per project on every `observer` frame, so Flow and summaries refetch. */
  observerTick: Record<string, number> = {}
  /** The project list couldn't be fetched: the backend is down or restarting. */
  serverDown = false
  private listeners = new Set<Listener>()
  private raf: number | null = null
  private poll: ReturnType<typeof setInterval> | null = null

  readonly source: SutraSource

  constructor(source: SutraSource) {
    this.source = source
    if (isMock(source)) source.onChange(() => this.emit())
  }

  subscribe = (l: Listener) => {
    this.listeners.add(l)
    return () => {
      this.listeners.delete(l)
    }
  }
  getVersion = () => this.version

  /** Coalesce bursts of events into one render per frame. */
  emit() {
    this.version += 1
    if (this.raf !== null) return
    const flush = () => {
      this.raf = null
      for (const l of this.listeners) l()
    }
    if (typeof requestAnimationFrame === 'function' && typeof document !== 'undefined' && !document.hidden) {
      this.raf = requestAnimationFrame(flush)
    } else {
      this.raf = 1
      queueMicrotask(flush)
    }
  }

  /**
   * Fetch the project list and stream every project, so the sidebar knows what needs you
   * (pending approvals, intake questions) without opening each one.
   */
  async refreshProjects() {
    let list: ProjectSummary[]
    try {
      list = await this.source.listProjects()
    } catch {
      if (!this.serverDown) {
        this.serverDown = true
        this.emit()
      }
      return []
    }
    const wasDown = this.serverDown
    this.serverDown = false
    for (const s of list) {
      this.summaries[s.id] = s
      this.ensure(s.id)
    }
    if (wasDown || list.length) this.emit()
    return list
  }

  /** Live mode: notice projects created elsewhere and a backend that went away or came back. */
  startPolling(ms = 4000) {
    if (this.poll || this.source.kind !== 'live') return
    this.poll = setInterval(() => {
      if (typeof document === 'undefined' || document.visibilityState === 'visible') void this.refreshProjects()
    }, ms)
  }

  ensure(id: string): ProjectEntry {
    let p = this.projects[id]
    if (!p) {
      p = {
        id,
        replayer: new Replayer(id),
        version: 0,
        cursor: null,
        backlogDone: false,
        connection: 'connecting',
        receivedAt: null,
        unsubscribe: null,
      }
      this.projects[id] = p
      this.connect(p)
    }
    return p
  }

  private connect(p: ProjectEntry) {
    p.unsubscribe = this.source.subscribe(p.id, p.replayer.all.at(-1)?.seq ?? 0, {
      onEvents: (events) => this.receive(p.id, events),
      onRunOutput: (o) => {
        ;(this.runOutput[o.run_id] ??= []).push({ stream: o.stream, text: o.text })
        this.emit()
      },
      onAgentStep: (step) => {
        const list = (this.steps[step.call_id] ??= [])
        list.push(step)
        if (list.length > STEPS_PER_CALL) list.splice(0, list.length - STEPS_PER_CALL)
        this.emit()
      },
      onObserver: () => {
        this.observerTick[p.id] = (this.observerTick[p.id] ?? 0) + 1
        this.emit()
      },
      onBacklogDone: () => {
        p.backlogDone = true
        this.emit()
      },
      onStatus: (s) => {
        p.connection = s
        if (s === 'open' && this.serverDown) void this.refreshProjects()
        this.emit()
      },
    })
  }

  /** Something observer-side changed here (an answer, a raised cap): refetch Flow and summaries. */
  bumpObserver(id: string) {
    this.observerTick[id] = (this.observerTick[id] ?? 0) + 1
    this.emit()
  }

  /** Throw away a project's events and stream them again (mock restart). */
  reset(id: string) {
    const p = this.projects[id]
    if (!p) return
    p.unsubscribe?.()
    delete this.projects[id]
    this.ensure(id)
    this.emit()
  }

  receive(id: string, events: SutraEvent[]) {
    const p = this.ensure(id)
    // A mock restart re-sequences from 1: start the project over.
    if (events.length && events[0].seq === 1 && p.replayer.length > 0) {
      p.replayer = new Replayer(id)
      p.cursor = null
    }
    p.replayer.push(...events)
    p.receivedAt = Date.now()
    p.version += 1
    this.emit()
  }

  setCursor(id: string, cursor: number | null) {
    const p = this.projects[id]
    if (!p) return
    p.cursor = cursor === null || cursor >= p.replayer.length ? null : Math.max(0, cursor)
    this.emit()
  }

  stateOf(id: string): SutraState | null {
    const p = this.projects[id]
    if (!p) return null
    return p.cursor === null ? p.replayer.head() : p.replayer.stateAt(p.cursor)
  }

  headOf(id: string): SutraState | null {
    return this.projects[id]?.replayer.head() ?? null
  }
}

/** Without `initStore` (tests, mostly) the store falls back to the live source. */
function createSource(): SutraSource {
  // The mock source (and its fixtures) loads only in mock mode: see `initStore`.
  return withToasts(new LiveSource())
}

let _store: SutraStore | null = null
export function getStore(): SutraStore {
  if (!_store) _store = new SutraStore(createSource())
  return _store
}
/** Create the app's store. Mock mode loads the mock source in its own chunk first. */
export async function initStore(): Promise<SutraStore> {
  if (!_store) {
    const source: SutraSource = EVENT_SOURCE === 'mock' ? new (await import('@/source/mock')).MockSource() : new LiveSource()
    _store = new SutraStore(withToasts(source))
  }
  return _store
}

/** Tests use their own store (e.g. a MockSource without autostart). */
export function setStore(s: SutraStore) {
  _store = s
}

/** Re-render when the store changes; `select` runs on each change. */
export function useStore<T>(select: (s: SutraStore) => T, deps: unknown[] = []): T {
  const store = getStore()
  const v = useSyncExternalStore(store.subscribe, store.getVersion)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useMemo(() => select(store), [v, store, ...deps])
}

/** The project's state at the scrubber cursor (or the live head). */
export function useProjectState(id: string | null): SutraState | null {
  return useStore((s) => (id ? s.stateOf(id) : null), [id])
}

export function useProjectEntry(id: string | null): ProjectEntry | null {
  return useStore((s) => (id ? (s.projects[id] ?? null) : null), [id])
}

// ---------------------------------------------------------------- sidebar sections (Q61)
export type SidebarSection = 'approval' | 'running' | 'ready' | 'failed'

export interface SidebarItem {
  id: string
  name: string
  goal: string
  status: ProjectStatus
  section: SidebarSection
  pending: number
  activeUnits: number
  lastTs: string | null
}

/** Things only the user can unblock: open approvals, unanswered intake questions, an undecided design. */
export function pendingForUser(s: SutraState): number {
  let n = s.approvalOrder.filter((id) => s.approvals[id].status === 'pending').length
  // A role that gave up waits for the user's Retry (or a change request), like an approval.
  // So does a held unit: it waits for the user's note or Stop.
  for (const u of Object.values(s.units)) n += u.driverFailures.length + (u.held ? 1 : 0)
  if (s.project.status === 'intake' && !s.project.cancelled) {
    if (s.intake.questions.length > 0 && !s.intake.answers) n += 1
    const designApproval = s.approvalOrder.some((id) => s.approvals[id].kind === 'design')
    if (!designApproval && designReady(s) && !s.intake.decision?.approved) n += 1
  }
  return n
}

/** The intake design is complete and waiting for the user's decision (Q55). */
export function designReady(s: SutraState): boolean {
  if (s.intake.decision?.approved) return false
  if (s.intake.decision && !s.intake.decision.approved && s.intake.decision.seq >= (s.intake.designSeq ?? 0)) return false
  if (s.intake.designSeq === null) return false
  return !!s.intake.identity && !!s.intake.contract
}

export function sidebarItem(id: string, s: SutraState | null, summary?: ProjectSummary): SidebarItem {
  if (!s || s.count === 0) {
    const status = summary?.status ?? 'intake'
    const pending = summary?.needs_approval ?? 0
    return {
      id,
      name: projectTitle(summary?.name) || id,
      goal: summary?.goal ?? '',
      status,
      section: pending > 0 ? 'approval' : status === 'failed' ? 'failed' : status === 'ready' ? 'ready' : 'running',
      pending,
      activeUnits: 0,
      lastTs: summary?.created_at ?? null,
    }
  }
  const pending = pendingForUser(s)
  const status = s.project.status
  return {
    id,
    name: projectTitle(s.project.name || summary?.name) || id,
    goal: s.project.goal,
    status,
    section: pending > 0 ? 'approval' : status === 'failed' ? 'failed' : status === 'ready' ? 'ready' : 'running',
    pending,
    activeUnits: Object.values(s.units).filter((u) => Object.keys(u.activeCalls).length > 0).length,
    lastTs: s.lastTs,
  }
}

export function useSidebar(): SidebarItem[] {
  return useStore((s) => {
    const ids = new Set([...Object.keys(s.summaries), ...Object.keys(s.projects)])
    return [...ids].map((id) => sidebarItem(id, s.headOf(id), s.summaries[id]))
  })
}

/** Live connection health: down (no API), reconnecting (a stream dropped), or ok. */
export function useConnection(): 'ok' | 'reconnecting' | 'down' {
  return useStore((s) => {
    if (s.source.kind !== 'live') return 'ok'
    if (s.serverDown) return 'down'
    return Object.values(s.projects).some((p) => p.connection === 'closed') ? 'reconnecting' : 'ok'
  })
}
