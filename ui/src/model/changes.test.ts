import { describe, expect, it } from 'vitest'
import { changedUnits, changeStatus } from './changes'
import { emptyState, type ChangeRequestModel, type SutraState } from './state'

const route = (at_unit_id: string, to: string | null, title = '') => ({
  seq: 1,
  route: { at_unit_id, to_existing_child: to, new_child: to ? null : { title }, reason: 'r' },
})
const change = (id: string, status: string, routes: unknown[] = []) => ({ id, status, routes }) as unknown as ChangeRequestModel

function project(status: string, ...changes: ChangeRequestModel[]): SutraState {
  const s = emptyState('p')
  s.project.status = status as SutraState['project']['status']
  for (const [id, title] of [['u-server', 'Server'], ['u-ui', 'Interface'], ['u-page', 'Page']]) s.units[id] = { title } as SutraState['units'][string]
  for (const c of changes) {
    s.changeRequests[c.id] = c
    s.changeRequestOrder.push(c.id)
  }
  return s
}

describe('changes during the run', () => {
  it('names the units that make the change, not the ones that pass it on', () => {
    const cr = change('a', 'running', [route('u-root', 'u-server'), route('u-root', 'u-ui'), route('u-ui', 'u-page'), route('u-ui', null, 'Index')])
    const s = project('running', cr)
    expect(changedUnits(cr, s)).toEqual(['Server', 'Page', 'Index'])
    expect(changeStatus(cr, s)).toBe('Applying now: Server, Page, Index')
    expect(changedUnits(change('b', 'running', [route('u-server', 'u-server')]), s)).toEqual(['Server']) // one unit does it all
  })
  it('says why a change waits', () => {
    const [first, second] = [change('a', 'running'), change('b', 'queued')]
    const s = project('running', first, second)
    expect(changeStatus(first, s)).toMatch(/finding the units/)
    expect(changeStatus(second, s)).toMatch(/once the change before it/)
    s.project.paused = true
    expect(changeStatus(second, s)).toMatch(/resume/)
    expect(changeStatus(second, project('ready', second))).toBe('Queued · #1')
  })
})
