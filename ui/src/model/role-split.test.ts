import { describe, expect, it } from 'vitest'
import { DEMO_FIXTURES } from '@/source/demo-fixtures'
import { partCalls, splitOf } from './role-split'

describe('a role that split its own decision', () => {
  const events = DEMO_FIXTURES.vsm
  const first = events.findIndex((e) => e.type === 'role_split')
  const top = events[first]
  const id = top.type === 'role_split' ? top.call_id : ''

  it('shows the axis, why, and each part with its own parts', () => {
    const s = splitOf(events, id)!
    expect(s.axis).toBe('topic group')
    expect(s.parts.map((p) => [p.title, p.state])).toEqual([['Physical chemistry', 'done'], ['Inorganic chemistry', 'done'], ['Organic chemistry', 'done']])
    expect(s.parts[2].split?.parts.map((p) => p.title)).toEqual(['Mechanisms', 'Analysis'])
    expect(splitOf(events, 'c1')).toBeNull()
  })

  it('follows the log: parts wait, run, then end', () => {
    expect(splitOf(events.slice(0, first + 1), id)!.parts.map((p) => p.state)).toEqual(['waiting', 'waiting', 'waiting'])
    expect(splitOf(events.slice(0, first + 3), id)!.parts.map((p) => p.state)).toEqual(['running', 'running', 'waiting'])
  })

  it('keeps the parts out of the list of steps', () => {
    expect(partCalls(events).size).toBe(5)
    expect(partCalls(events).has(id)).toBe(false)
  })
})
