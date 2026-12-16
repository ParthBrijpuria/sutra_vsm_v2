import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SutraEvent } from '@/model/events'
import { foldEvents } from '@/model/fold'
import { MockSource } from './mock'

afterEach(() => vi.useRealTimers())

describe('MockSource', () => {
  it('runs a deliverable: started event, output frames, finished event', async () => {
    vi.useFakeTimers()
    const src = new MockSource({ autostart: false })
    const events: SutraEvent[] = []
    const output: string[] = []
    src.subscribe('p-split', 0, { onEvents: (e) => events.push(...e), onRunOutput: (o) => output.push(o.text) })
    src.skipToEnd('p-split')
    const { runId, kind } = await src.runDeliverable('p-split', 1) // the Settlement CLI script
    vi.advanceTimersByTime(4000)
    const s = foldEvents(events)
    expect(s.deliverableRuns[runId].command).toBeTruthy()
    expect(s.deliverableRuns[runId].finished?.exitCode).toBe(0)
    expect(output.length).toBeGreaterThan(3)
    expect(kind).toBe('run')
  })

  it('stops a running web app with a null exit code', async () => {
    vi.useFakeTimers()
    const src = new MockSource({ autostart: false })
    const events: SutraEvent[] = []
    src.subscribe('p-split', 0, { onEvents: (e) => events.push(...e) })
    src.skipToEnd('p-split')
    const { runId, kind, url } = await src.runDeliverable('p-split', 0)
    expect([kind, url]).toEqual(['run', null]) // npm run dev is a run command, not a serve one
    vi.advanceTimersByTime(4000)
    expect(foldEvents(events).deliverableRuns[runId].finished).toBeNull()
    await src.stopDeliverableRun('p-split', runId)
    expect(foldEvents(events).deliverableRuns[runId].finished?.exitCode).toBeNull()
  })

  it('emits change-request edit and withdraw events', async () => {
    const src = new MockSource({ autostart: false })
    const events: SutraEvent[] = []
    src.subscribe('p-small', 0, { onEvents: (e) => events.push(...e) })
    await src.editChangeRequest('p-small', 'cr1', 'new text')
    await src.removeChangeRequest('p-small', 'cr1')
    expect(events.map((e) => e.type)).toEqual(['change_request_edited', 'change_request_withdrawn'])
  })
})

describe('mock interactivity', () => {
  it('waits for the user only in the small demo; split and failed play to the end', async () => {
    vi.useFakeTimers()
    const m = new MockSource({ speed: 50 })
    await vi.advanceTimersByTimeAsync(120_000)
    expect(m.playback('p-split')).toMatchObject({ finished: true, interactive: false })
    expect(m.playback('p-failed')).toMatchObject({ finished: true, interactive: false })
    expect(m.playback('p-small')).toMatchObject({ finished: false, interactive: true, waitingFor: 'intake_answered' })
    vi.useRealTimers()
  })
})

describe('mock retry', () => {
  it('answers a retry with driver_retried for that failure', async () => {
    const m = new MockSource({ autostart: false })
    const got: SutraEvent[] = []
    m.subscribe('p-small', 0, { onEvents: (es) => got.push(...es) })
    const p = (m as unknown as { players: Map<string, { emit(e: object): SutraEvent }> }).players.get('p-small')!
    const f = p.emit({ type: 'driver_failed', unit_id: 'u-root', role: 's4', trigger_seq: 1, error: 'x', retryable: true, ts: '' })
    await m.retryUnit('p-small', 'u-root', f.seq)
    expect(got.at(-1)).toMatchObject({ type: 'driver_retried', failure_seq: f.seq, role: 's4' })
    await expect(m.retryUnit('p-small', 'u-root', 12345)).rejects.toThrow()
  })
})
