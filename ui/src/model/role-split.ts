import type { JobSplit, Role } from '@/contracts/types'
import type { SutraEvent } from '@/model/events'

/** One part of a decision its role split: its call, once started, and its own parts if it split again. */
export interface SplitPart {
  title: string
  brief: string
  callId: string | null
  state: 'waiting' | 'running' | 'done' | 'failed'
  ms: number | null
  split: RoleSplitView | null
}

export interface RoleSplitView {
  role: Role
  axis: string
  reason: string
  parts: SplitPart[]
}

/** The split a call answered with (the log's `role_split`), with how each part is doing; null if it did the job itself. */
export function splitOf(events: readonly SutraEvent[], callId: string | null | undefined): RoleSplitView | null {
  const found = callId ? events.find((e) => e.type === 'role_split' && e.call_id === callId) : undefined
  if (found?.type !== 'role_split') return null
  const split: JobSplit = found.split
  return {
    role: found.role,
    axis: split.axis,
    reason: split.reason,
    parts: split.parts.map((p) => {
      // Its calls: a repair, a second try and the join of its own parts carry the same title. The one that split matters most.
      const calls = events.flatMap((e) => (e.type === 'agent_call_started' && e.parent_call_id === callId && e.part === p.title ? [e.call_id] : []))
      const inner = calls.map((id) => splitOf(events, id)).find(Boolean) ?? null
      const last = calls.at(-1) ?? null
      const end = events.find((e) => e.type === 'agent_call_finished' && e.call_id === last)
      const ended = end?.type === 'agent_call_finished' ? end : null
      const innerBusy = !!inner?.parts.some((x) => x.state === 'waiting' || x.state === 'running')
      return {
        title: p.title,
        brief: p.brief,
        callId: last,
        state: !last ? 'waiting' : !ended || innerBusy ? 'running' : ended.ok ? 'done' : 'failed',
        ms: ended?.duration_ms ?? null,
        split: inner,
      }
    }),
  }
}

/** Calls that do a part of another call's job, and the joins inside a part: shown inside that call, not as steps of their own. */
export function partCalls(events: readonly SutraEvent[]): Set<string> {
  const ids = new Set<string>()
  for (const e of events) if (e.type === 'agent_call_started' && (e.part || (e.parent_call_id && ids.has(e.parent_call_id)))) ids.add(e.call_id)
  return ids
}
