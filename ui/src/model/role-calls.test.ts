import { describe, expect, it } from 'vitest'
import { FIXTURES } from '@/source/mock'
import { mockCallPrompt, mockCallSteps, mockCallTranscript, mockUnitCalls, STEPS_AT_START } from '@/source/mock-calls'
import type { AgentStep } from '@/source/types'
import { callsOf } from './vsm'
import { callEvents, cursorOf, mergeSteps, shortTool, shownAt, toolLabel } from './role-calls'

const step = (index: number | undefined, ts: string, summary = `s${index}`): AgentStep => ({
  project_id: 'p', unit_id: 'u', role: 'leaf', call_id: 'c', ts, kind: 'tool', summary, index,
})

describe('role panel model', () => {
  it('merges stored and live steps once each, in index order', () => {
    const stored = [step(0, '2026-12-17T10:00:00Z'), step(1, '2026-12-17T10:00:01Z')]
    const live = [step(1, '2026-12-17T10:00:01Z'), step(3, '2026-12-17T10:00:02Z'), step(2, '2026-12-17T10:00:02Z')]
    expect(mergeSteps(stored, live).map((s) => s.index)).toEqual([0, 1, 2, 3])
    // without an index (an older server), by time, and a repeat counted once
    const a = step(undefined, '2026-12-17T10:00:05Z', 'a')
    expect(mergeSteps([a], [a, step(undefined, '2026-12-17T10:00:04Z', 'b')]).map((s) => s.summary)).toEqual(['b', 'a'])
  })

  it('cursor: replaying only before the end of the log', () => {
    const ev = FIXTURES.vsm
    expect(cursorOf(ev, ev.length)).toMatchObject({ replaying: false, seq: ev.at(-1)!.seq })
    const c = cursorOf(ev, 10)
    expect(c).toEqual({ replaying: true, ts: ev[9].ts, seq: ev[9].seq })
    expect(shownAt(ev[9].ts, c)).toBe(true)
    expect(shownAt(ev[10].ts, c)).toBe(ev[10].ts === ev[9].ts)
    expect(shownAt('2099-01-01T00:00:00Z', cursorOf(ev, ev.length))).toBe(true)
  })

  it('short tool names', () => {
    expect(shortTool('mcp__sutra__submit_deliverable')).toBe('submit_deliverable')
    expect(shortTool('mcp__claude_ai_Gmail__send')).toBe('claude_ai_Gmail: send')
    expect(shortTool('Bash')).toBe('Bash')
    expect(toolLabel('Read', 'read a.txt')).toBeNull()
    expect(toolLabel('mcp__sutra__submit_deliverable', 'submit_deliverable {"files": []}')).toBeNull()
    expect(toolLabel('Bash', 'npm test')).toBe('Bash')
    expect(toolLabel('', 'x')).toBeNull()
  })

  it("a call's events: its record's seq range, cut at the cursor", () => {
    const ev = FIXTURES.vsm
    const records = mockUnitCalls(ev, 'u-notes', 'leaf')
    const work = records[0]
    const calls = callsOf(ev, ev.length, 'u-notes', 'leaf')
    const call = calls.find((c) => c.callId === work.call_id)!
    const all = callEvents(call, work, ev, ev.at(-1)!.seq)
    expect(all.map((e) => e.type)).toContain('deliverable_submitted')
    expect(all.every((e) => e.seq >= work.started_seq && e.seq <= work.events_to_seq && e.unit_id === 'u-notes')).toBe(true)
    expect(all.some((e) => e.type === 'agent_call_finished' || e.type === 'budget_consumed')).toBe(false)
    expect(callEvents(call, work, ev, work.started_seq + 1).length).toBeLessThan(all.length)
    expect(callEvents(call, null, ev, ev.at(-1)!.seq)).toEqual(call.produced)
  })
})

describe('mock role-panel data', () => {
  const ev = FIXTURES.vsm

  it("lists a unit's calls with the engine's record shape", () => {
    const all = mockUnitCalls(ev, 'u-notes')
    expect(all.map((c) => c.role)).toEqual(['leaf', 's3*', 'leaf'])
    expect(mockUnitCalls(ev, 'u-notes', 'leaf')).toHaveLength(2)
    const [first, second] = all
    expect(first.events_to_seq).toBe(second.started_seq - 1)
    expect(first).toMatchObject({ ok: true, turns: 5, cost_usd: 0.04 })
    expect(all.at(-1)!.events_to_seq).toBe(ev.at(-1)!.seq)
  })

  it('a running call has made its first steps only; a finished one all, inside its window', () => {
    const [rec] = mockUnitCalls(ev, 'u-notes', 'leaf')
    const done = mockCallSteps(ev, rec.call_id)
    expect(done.map((s) => s.index)).toEqual(done.map((_, i) => i))
    expect(done.every((s) => s.ts > rec.started_at && s.ts < rec.finished_at!)).toBe(true)
    const running = mockCallSteps(ev.slice(0, ev.findIndex((e) => e.seq === rec.started_seq) + 1), rec.call_id)
    expect(running).toEqual(done.slice(0, STEPS_AT_START))
    expect(done.every((s) => s.summary.length <= 200)).toBe(true)
  })

  it('a failed call shows its failing step', () => {
    const failed = ev.find((e) => e.type === 'agent_call_finished' && !e.ok)
    if (!failed || failed.type !== 'agent_call_finished') return
    const start = ev.find((e) => e.type === 'agent_call_started' && e.call_id === failed.call_id)
    if (start?.type === 'agent_call_started' && start.role === 'leaf')
      expect(mockCallSteps(ev, failed.call_id).some((s) => s.ok === false)).toBe(true)
  })

  it('the transcript folds each tool call with its result; the prompt carries the contract', () => {
    const [rec] = mockUnitCalls(ev, 'u-notes', 'leaf')
    const t = mockCallTranscript(ev, rec.call_id)!
    const tools = t.items.filter((i) => i.kind === 'tool')
    expect(tools).toHaveLength(5)
    expect(tools.every((i) => i.ok !== undefined && i.detail)).toBe(true)
    const p = mockCallPrompt(ev, rec.call_id)!
    expect(p.message).toContain('Every syllabus topic has a page')
    expect(p.system_prompt).toContain('Worker (S1)')
    expect(mockCallPrompt(ev, 'nope')).toBeNull()
  })
})
