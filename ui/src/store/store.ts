import { useMemo, useSyncExternalStore } from 'react'
import type { ProjectStatus, ProjectSummary } from '@/contracts/types'
import { EVENT_SOURCE } from '@/config'
import type { SutraEvent } from '@/model/events'
import { Replayer } from '@/model/replayer'
import type { SutraState } from '@/model/state'
import { LiveSource } from '@/source/live'
import { MockSource } from '@/source/mock'
import type { SutraSource } from '@/source/types'

export interface ProjectEntry {
  id: string
  replayer: Replayer
  /** Bumped on every new event. */
  version: number
  /** Number of events shown, or null to follow the live head. */
  cursor: number | null
  backlogDone: boolean
  connection: 'connecting' | 'open' | 'closed'
  unsubscribe: (() => void) | null
}

/** Edits to queued change requests made in this session (no events exist for them yet). */
export type ChangeRequestOverlay = Record<string, { text?: string; removed?: boolean }>

type Listener = () => void

export class SutraStore {
  version = 0
  projects: Record<string, ProjectEntry> = {}
  summaries: Record<string, ProjectSummary> = {}
  overlays: Record<string, ChangeRequestOverlay> = {}
  private listeners = new Set<Listener>()
  private raf: number | null = null

  readonly source: SutraSource

  constructor(source: SutraSource) {
    this.source = source
    if (source instanceof MockSource) source.onChange(() => this.emit())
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

  async refreshProjects() {
    const list = await this.source.listProjects()
    for (const s of list) this.summaries[s.id] = s
    if (this.source.kind === 'mock') for (const s of list) this.ensure(s.id)
    this.emit()
    return list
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
      onBacklogDone: () => {
        p.backlogDone = true
        this.emit()
      },
      onStatus: (s) => {
        p.connection = s
        this.emit()
      },
    })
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
    p.version += 1
    this.emit()
  }

  setCursor(id: string, cursor: number | null) {
    const p = this.projects[id]
    if (!p) return
    p.cursor = cursor === null || cursor >= p.replayer.length ? null : Math.max(0, cursor)
    this.emit()
  }

  overlay(projectId: string, crId: string, patch: { text?: string; removed?: boolean }) {
    const o = (this.overlays[projectId] ??= {})
    o[crId] = { ...o[crId], ...patch }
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

function createSource(): SutraSource {
  return EVENT_SOURCE === 'live' ? new LiveSource() : new MockSource()
}

let _store: SutraStore | null = null
export function getStore(): SutraStore {
  if (!_store) _store = new SutraStore(createSource())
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
  const root = s.project.rootUnitId ? s.units[s.project.rootUnitId] : null
  return !!s.intake.identity && (!!s.intake.structure || !!root?.contract)
}

export function sidebarItem(id: string, s: SutraState | null, summary?: ProjectSummary): SidebarItem {
  if (!s || s.count === 0) {
    const status = summary?.status ?? 'intake'
    const pending = summary?.needs_approval ?? 0
    return {
      id,
      name: summary?.name ?? id,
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
    name: s.project.name || summary?.name || id,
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
