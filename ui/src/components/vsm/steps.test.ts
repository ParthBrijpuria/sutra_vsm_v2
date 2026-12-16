import { describe, expect, it } from 'vitest'
import { mergeSteps, stepAt, type AgentStep } from './steps'

const step = (index: number, ts: string, summary = `s${index}`): AgentStep => ({ project_id: 'p', unit_id: 'u', role: 'leaf', call_id: 'c', ts, kind: 'tool', summary, index })

describe('the step line', () => {
  it('merges stored and streamed steps once each, in order', () => {
    const stored = [step(0, '2026-01-01T00:00:01Z'), step(1, '2026-01-01T00:00:02Z')]
    const streamed = [step(1, '2026-01-01T00:00:02Z'), step(3, '2026-01-01T00:00:03Z'), step(2, '2026-01-01T00:00:03Z')]
    expect(mergeSteps(stored, streamed).map((s) => s.index)).toEqual([0, 1, 2, 3])
  })
  it('shows the newest step at the event clock, so replay matches live', () => {
    const steps = mergeSteps([step(0, '2026-01-01T00:00:01Z'), step(1, '2026-01-01T00:00:05Z')])
    expect(stepAt(steps, Date.parse('2026-01-01T00:00:00Z'))).toBeNull()
    expect(stepAt(steps, Date.parse('2026-01-01T00:00:03Z'))?.index).toBe(0)
    expect(stepAt(steps, Date.parse('2026-01-01T00:00:09Z'))?.index).toBe(1)
  })
})
