// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { SutraEvent } from '@/model/events'
import { foldEvents } from '@/model/fold'
import { FIXTURES } from '@/source/mock'
import { mockCallSteps } from '@/source/mock-calls'
import { quietStore } from '@/test/helpers'
import { RolePanel } from './role-panel'

const flush = () => act(() => new Promise((r) => setTimeout(r, 0)))
const EVENTS = FIXTURES.vsm
const startOf = (unit: string, role: string, purpose: string) =>
  EVENTS.find((e) => e.type === 'agent_call_started' && e.unit_id === unit && e.role === role && e.purpose === purpose) as SutraEvent & { call_id: string }

/** The panel over p-vsm played to the end in the mock, with the scrubber at `count` events (all by default). */
async function panel(unitId: string, role: 'leaf' | 's3*' | 's3', count = EVENTS.length) {
  const { store, source } = quietStore()
  source.skipToEnd('p-vsm')
  const state = foldEvents(EVENTS.slice(0, count), 'p-vsm')
  const view = render(<RolePanel state={state} events={EVENTS} unitId={unitId} role={role} onClose={() => {}} onUnit={() => {}} />)
  await flush()
  return { store, source, view, state }
}

async function openCall(i: number, tab = 'Steps') {
  const call = screen.getAllByTestId('role-call')[i]
  await userEvent.click(within(call).getAllByRole('button')[0])
  await userEvent.click(within(call).getByRole('tab', { name: tab }))
  await flush()
  return call
}

describe('RolePanel', () => {
  it("lists the role's calls in the unit, newest first, with their outcome", async () => {
    await panel('u-notes', 'leaf')
    const calls = screen.getAllByTestId('role-call')
    expect(calls.map((c) => c.querySelector('.truncate')?.textContent)).toEqual(['rework: add sources', 'work'])
    expect(calls.every((c) => c.getAttribute('data-status') === 'ok')).toBe(true)
    expect(calls[1]).toHaveTextContent(/9s · 5 turns · \$0\.04/)
  })

  it('shows the limit a worker reported, only in the panel of the worker', async () => {
    const { view } = await panel('u-quiz', 'leaf')
    expect(screen.getByTestId('limit-report')).toHaveTextContent('Decision:')
    view.unmount()
    await panel('u-quiz', 's3*')
    expect(screen.queryByTestId('limit-report')).toBeNull()
  })

  it('Steps: the streamed steps of a call, tools with their results', async () => {
    await panel('u-notes', 'leaf')
    const call = await openCall(1)
    const steps = within(call).getAllByTestId('call-step')
    expect(steps.map((s) => s.getAttribute('data-kind'))).toEqual(['text', 'tool', 'result', 'tool', 'result', 'tool', 'result', 'tool', 'result', 'tool', 'result', 'text'])
    expect(steps[1]).toHaveTextContent(/^\+0sread CONTRACT\.md$/) // the summary already says what it did
    expect(steps[7]).toHaveTextContent('Bash')
    expect(steps[9]).toHaveTextContent('submit_deliverable') // a Sutra tool, without its mcp__sutra__ prefix
    expect(steps[0]).toHaveTextContent('+0s')
  })

  it('Transcript: normalised items, a tool call folded to one line that expands', async () => {
    await panel('u-notes', 'leaf')
    const call = await openCall(1, 'Transcript')
    const items = within(call).getAllByTestId('transcript-item')
    expect(items[0]).toHaveAttribute('data-role', 'user')
    expect(items[0]).toHaveTextContent('Notes for every topic')
    const tool = items.find((i) => i.getAttribute('data-kind') === 'tool' && /write/.test(i.textContent ?? ''))!
    expect(tool).toHaveTextContent('write output/notes.md')
    expect(tool).not.toHaveTextContent('File created successfully')
    await userEvent.click(within(tool).getByRole('button'))
    expect(tool).toHaveTextContent('File created successfully')
  })

  it("Instructions and Message: what the call was sent", async () => {
    await panel('u-notes', 'leaf')
    const call = await openCall(0, 'Instructions')
    expect(within(call).getByTestId('call-instructions')).toHaveTextContent('You are a Worker (S1)')
    await userEvent.click(within(call).getByRole('tab', { name: 'Message' }))
    await flush()
    expect(within(call).getByTestId('call-message')).toHaveTextContent('# rework: add sources')
    expect(within(call).getByTestId('call-message')).toHaveTextContent('Sources are cited')
  })

  it("Events: the call's seq range, up to the unit's next call", async () => {
    await panel('u-notes', 'leaf')
    const call = await openCall(1, 'Events')
    const ev = within(call).getByTestId('call-events')
    expect(ev).toHaveTextContent(/permission|Fetch the AQA syllabus/i)
    expect(ev).toHaveTextContent(/Notes for 12 topics/)
  })

  it('replay: before a call ends it is running and shows only the steps made by then', async () => {
    const resolved = EVENTS.findIndex((e) => e.type === 'approval_resolved' && e.approval_id === 'ap-fetch')
    await panel('u-notes', 'leaf', resolved + 1)
    expect(screen.getByTestId('role-panel-replay')).toBeInTheDocument()
    const calls = screen.getAllByTestId('role-call')
    expect(calls).toHaveLength(1)
    expect(calls[0]).toHaveAttribute('data-status', 'running')
    const call = await openCall(0)
    const cut = Date.parse(EVENTS[resolved].ts)
    const all = mockCallSteps(EVENTS, startOf('u-notes', 'leaf', 'work').call_id)
    const shown = within(call).getAllByTestId('call-step')
    expect(shown.length).toBe(all.filter((s) => Date.parse(s.ts) <= cut).length)
    expect(shown.length).toBeLessThan(all.length)
    expect(within(call).queryByTestId('steps-live')).toBeNull() // replay isn't live
  })

  it('live: steps streamed while a call runs are appended, once each', async () => {
    const started = startOf('u-notes', 'leaf', 'work')
    const at = EVENTS.indexOf(started) + 1
    const { store } = quietStore()
    const { source } = { source: store.source as import('@/source/mock').MockSource }
    // the mock has played up to the call's start: it is running there
    const live = EVENTS.slice(0, at)
    ;(source as unknown as { players: Map<string, { emitted: SutraEvent[] }> }).players.get('p-vsm')!.emitted = live
    const state = foldEvents(live, 'p-vsm')
    render(<RolePanel state={state} events={live} unitId="u-notes" role="leaf" onClose={() => {}} onUnit={() => {}} />)
    await flush()
    const call = await openCall(0)
    expect(within(call).getAllByTestId('call-step')).toHaveLength(2)
    expect(within(call).getByTestId('steps-live')).toBeInTheDocument()
    const later = mockCallSteps(EVENTS, started.call_id).slice(1, 4) // one already stored, two new
    await act(async () => {
      store.steps[started.call_id] = later
      store.emit()
      await new Promise((r) => setTimeout(r, 50)) // the store coalesces renders per frame
    })
    expect(within(call).getAllByTestId('call-step')).toHaveLength(4)
    // a step of another project with the same call id is not this call's
    await act(async () => {
      store.steps[started.call_id] = [...later, { ...later[0], project_id: 'p-other', index: 99 }]
      store.emit()
      await new Promise((r) => setTimeout(r, 50))
    })
    expect(within(call).getAllByTestId('call-step')).toHaveLength(4)
  })

  it('a call whose prompt or transcript is not recorded says so', async () => {
    const { source } = await panel('u-notes', 'leaf')
    source.callPrompt = async () => {
      throw Object.assign(new Error('x'), { detail: 'calls before prompts were recorded have none' })
    }
    source.callTranscript = async (_p, c) => ({ call_id: c, session_id: 's', found: false, items: [] })
    const call = await openCall(0, 'Instructions')
    expect(within(call).getByTestId('prompt-missing')).toHaveTextContent('calls before prompts were recorded have none')
    await userEvent.click(within(call).getByRole('tab', { name: 'Transcript' }))
    await flush()
    expect(within(call).getByTestId('transcript-missing')).toBeInTheDocument()
  })

  it('a role with no calls in the unit', async () => {
    await panel('u-notes', 's3')
    expect(screen.getByTestId('role-panel')).toHaveTextContent("hasn't made any calls")
  })
})
