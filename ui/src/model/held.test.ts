import { describe, expect, it } from 'vitest'
import { FIXTURES, MockSource } from '@/source/mock'
import { pendingForUser } from '@/store/store'
import { waitingOn } from '@/components/project/waiting-chip'
import type { SutraEvent } from './events'
import { applyEvent, foldEvents } from './fold'
import { describe as describeEvent, milestoneOf } from './labels'

const tail = (s: ReturnType<typeof foldEvents>) => {
  let seq = s.lastSeq
  return (e: Record<string, unknown>) => {
    const ev = { seq: ++seq, ts: '2026-12-16T11:00:00Z', project_id: 'p-split', ...e } as SutraEvent
    applyEvent(s, ev)
    return ev
  }
}

describe('held units', () => {
  it('holds until released, counts as needing the user, and reads well in the timeline', () => {
    const s = foldEvents(FIXTURES.split)
    const before = pendingForUser(s)
    const ev = tail(s)
    const held = ev({ unit_id: 'u-be', type: 'unit_held', reason: 'The audit keeps failing on c1 and no amendment helped.', needs: 'note_or_stop' })
    expect(s.units['u-be'].held).toMatchObject({ seq: held.seq, reason: 'The audit keeps failing on c1 and no amendment helped.' })
    expect(pendingForUser(s)).toBe(before + 1)
    expect(waitingOn(s)).toMatchObject({ kind: 'held', text: 'Backend is waiting for your note', action: 'Write' })
    expect(describeEvent(held, s).text).toBe('Backend is waiting for your note: The audit keeps failing on c1 and no amendment helped.')
    expect(milestoneOf(held)?.label).toBe('Waiting for your note')

    const note = ev({ unit_id: 'u-be', type: 'unit_released', by: 'note', note: 'Use integer paise' })
    expect(s.units['u-be'].held).toBeNull()
    expect(pendingForUser(s)).toBe(before)
    expect(s.units['u-be'].eventSeqs.slice(-2)).toEqual([held.seq, note.seq])
    expect(describeEvent(note, s).text).toBe('You sent Backend a note: Use integer paise')
    const stop = { ...note, by: 'stop', note: '' } as SutraEvent
    expect(describeEvent(stop, s)).toEqual({ text: 'You stopped Backend', tone: 'bad' })
    expect(milestoneOf(stop)?.label).toBe('Unit stopped')
    expect(describeEvent({ ...note, by: 'new_work' } as SutraEvent, s).text).toBe('Backend picked up new work and carries on')
  })

  it('the mock answers notes and stops only for a held unit, and refuses an empty note', async () => {
    const src = new MockSource({ autostart: false })
    const events: SutraEvent[] = []
    src.subscribe('p-split', 0, { onEvents: (e) => events.push(...e) })
    src.skipToEnd('p-split')
    await expect(src.sendUnitNote('p-split', 'u-be', 'hi')).rejects.toThrow(/isn't waiting/)
    const p = (src as unknown as { player(id: string): { emit(e: Partial<SutraEvent>): void } }).player('p-split')
    p.emit({ unit_id: 'u-be', type: 'unit_held', reason: 'stuck', needs: 'note_or_stop', ts: '2026-12-16T11:00:00Z' } as Partial<SutraEvent>)
    await expect(src.sendUnitNote('p-split', 'u-be', '   ')).rejects.toThrow(/empty/)
    await src.sendUnitNote('p-split', 'u-be', ' Use paise ')
    expect(events.at(-1)).toMatchObject({ type: 'unit_released', unit_id: 'u-be', by: 'note', note: 'Use paise' })
    await expect(src.stopUnit('p-split', 'u-be')).rejects.toThrow(/isn't waiting/)
    p.emit({ unit_id: 'u-be', type: 'unit_held', reason: 'stuck again', needs: 'note_or_stop', ts: '2026-12-16T11:00:01Z' } as Partial<SutraEvent>)
    await src.stopUnit('p-split', 'u-be')
    expect(events.at(-1)).toMatchObject({ type: 'unit_released', by: 'stop' })
    expect(foldEvents(events).units['u-be'].held).toBeNull()
  })
})
