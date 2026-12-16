import type { SutraEvent } from '@/model/events'
import type { RoleCall } from '@/model/vsm'
import type { AgentStep, CallRecord } from '@/source/types'

/** The role panel's pure parts (docs/vsm-view.md 14): replay cuts, step merging, a call's events. */

export interface Cursor {
  /** The scrubber is before the end of the log. */
  replaying: boolean
  /** The time and seq of the last event shown (null on an empty log). */
  ts: string | null
  seq: number
}

export function cursorOf(events: readonly SutraEvent[], count: number): Cursor {
  const last = events[Math.min(count, events.length) - 1]
  return { replaying: count < events.length, ts: last?.ts ?? null, seq: last?.seq ?? 0 }
}

/** At or before the cursor's time (always, when live). */
export function shownAt(ts: string, cursor: Cursor): boolean {
  return !cursor.replaying || !cursor.ts || Date.parse(ts) <= Date.parse(cursor.ts)
}

export function stepKey(s: AgentStep): string {
  return s.index !== undefined && s.index !== null ? `i${s.index}` : `${s.ts}|${s.kind}|${s.summary}`
}

/** Stored steps plus the ones streamed since, once each, in call order (index, then time). */
export function mergeSteps(stored: readonly AgentStep[], live: readonly AgentStep[]): AgentStep[] {
  const byKey = new Map<string, AgentStep>()
  for (const s of [...stored, ...live]) byKey.set(stepKey(s), s)
  return [...byKey.values()].sort((a, b) => (a.index ?? 0) - (b.index ?? 0) || Date.parse(a.ts) - Date.parse(b.ts))
}

/** `mcp__sutra__submit_deliverable` -> `submit_deliverable`; another server's tool as `server: tool`; built-ins as they are. */
export function shortTool(name: string): string {
  const m = /^mcp__(.+?)__(.+)$/.exec(name)
  return m ? (m[1] === 'sutra' ? m[2] : `${m[1]}: ${m[2]}`) : name
}

// Tools whose summary already names the action ("read a.txt", "search 'x'", "fetch https://..."): no label.
const SELF_DESCRIBED = new Set(['Read', 'Write', 'Edit', 'MultiEdit', 'NotebookEdit', 'Glob', 'Grep', 'WebFetch', 'WebSearch', 'Task', 'Agent', 'TodoWrite'])

/** The label to show before a tool step's summary, or null when the summary already says it. */
export function toolLabel(tool: string | null | undefined, summary: string): string | null {
  if (!tool || SELF_DESCRIBED.has(tool)) return null
  const short = shortTool(tool)
  return summary.startsWith(short) ? null : short
}

const QUIET = new Set(['agent_call_started', 'agent_call_finished', 'budget_consumed'])

/** The call's events: the server's seq range for it (engine.md), cut at the cursor; the fold's guess until the record loads. */
export function callEvents(call: RoleCall, record: CallRecord | null, events: readonly SutraEvent[], cursorSeq: number): SutraEvent[] {
  if (!record) return call.produced.filter((e) => e.seq <= cursorSeq)
  return events.filter(
    (e) => e.unit_id === record.unit_id && e.seq >= record.started_seq && e.seq <= record.events_to_seq && e.seq <= cursorSeq && !QUIET.has(e.type),
  )
}
