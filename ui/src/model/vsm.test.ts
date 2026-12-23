import { describe, expect, it } from 'vitest'
import { FIXTURES } from '@/source/mock'
import { foldEvents } from './fold'
import type { SutraEvent } from './events'
import { actingUnitOf, ancestry, branchOf, callsOf, diagramPulses, edgeHistory, functionsOf, roleView } from './vsm'
import { layoutDiagram } from '@/components/vsm/layout'

const vsm = FIXTURES.vsm
const big = FIXTURES.big

/** The state right after the first event matching `pick`, and that event. */
function at(events: SutraEvent[], pick: (e: SutraEvent) => boolean) {
  const i = events.findIndex(pick)
  if (i < 0) throw new Error('no such event')
  return { s: foldEvents(events.slice(0, i + 1), events[0].project_id), e: events[i], i }
}

describe('demo fixtures', () => {
  it('the big organisation has 50 units, 7 under the root, and work in flight', () => {
    const s = foldEvents(big, 'p-big')
    expect(Object.keys(s.units)).toHaveLength(50)
    expect(s.units['u-root'].children).toHaveLength(7)
    expect(Object.values(s.units).some((u) => Object.keys(u.activeCalls).length > 0)).toBe(true)
  })
  it('the interaction demo ends ready, two levels deep', () => {
    const s = foldEvents(vsm, 'p-vsm')
    expect(s.project.status).toBe('ready')
    expect(ancestry(s, 'u-quiz')).toEqual(['u-root', 'u-practice', 'u-quiz'])
    expect(branchOf(s, 'u-root', 'u-quiz')).toBe('u-practice')
    expect(branchOf(s, 'u-practice', 'u-notes')).toBeNull()
  })
})

describe('role state', () => {
  it('is working during a call, with its purpose', () => {
    const { s } = at(vsm, (e) => e.type === 'agent_call_started' && e.role === 's4' && e.unit_id === 'u-root')
    const v = roleView(s, 'u-root', 's4')
    expect(v.status).toBe('working')
    expect(v.call?.purpose).toBe('activities and complexity drivers')
    expect(roleView(s, 'u-root', 's3').status).not.toBe('working')
  })
  it('just finished shows the outcome, then settles', () => {
    const { s, i } = at(vsm, (e) => e.type === 'audit_completed' && e.unit_id === 'u-root' && !e.result.passed)
    expect(roleView(s, 'u-root', 's3*')).toMatchObject({ status: 'finished', outcome: { text: '✗ Notes failed c2 → rework', tone: 'bad' } })
    const later = foldEvents(vsm.slice(0, i + 30), 'p-vsm')
    expect(roleView(later, 'u-root', 's3*').status).not.toBe('finished')
  })
  it('waits on you while a permission is open, on the role whose call asked', () => {
    const { s } = at(vsm, (e) => e.type === 'approval_requested' && e.approval_id === 'ap-fetch')
    expect(roleView(s, 'u-notes', 'leaf')).toMatchObject({ status: 'waiting', waitingFor: 'Fetch the AQA syllabus' })
  })
  it("a unit with no children has nothing to coordinate", () => {
    const s = foldEvents(vsm, 'p-vsm')
    expect(roleView(s, 'u-notes', 's2').dormant).toBe(true)
    expect(roleView(s, 'u-practice', 's2').dormant).toBe(false)
  })
})

describe('pulses: each interaction travels its edge', () => {
  const pulse = (pick: (e: SutraEvent) => boolean, unit = 'u-root') => {
    const { s, e } = at(vsm, pick)
    return diagramPulses(e, s, unit).filter((p) => p.edge)
  }
  it('contract: Manager → child', () => {
    expect(pulse((e) => e.type === 'contract_signed' && e.contract.unit_id === 'u-notes')).toMatchObject([{ edge: 'cmd:u-notes', reverse: false, label: 'contract' }])
  })
  it('submission: child → Manager; deeper ones only flash the child', () => {
    expect(pulse((e) => e.type === 'deliverable_submitted' && e.unit_id === 'u-style')).toMatchObject([{ edge: 'cmd:u-style', reverse: true, label: 'submitted: Stylesheet ready' }])
    expect(pulse((e) => e.type === 'deliverable_submitted' && e.unit_id === 'u-quiz')).toEqual([])
    expect(pulse((e) => e.type === 'deliverable_submitted' && e.unit_id === 'u-quiz', 'u-practice')).toMatchObject([{ edge: 'cmd:u-quiz', reverse: true }])
  })
  it('audit pass and fail: the Auditor reports to the Manager', () => {
    expect(pulse((e) => e.type === 'audit_completed' && e.unit_id === 'u-root' && e.result.passed)).toMatchObject([{ edge: 'audit', reverse: true, tone: 'good', label: '✓ Notes passed 2/2' }])
    expect(pulse((e) => e.type === 'audit_completed' && e.unit_id === 'u-root' && !e.result.passed)).toMatchObject([{ edge: 'audit', tone: 'bad', label: '✗ Notes failed c2', flash: 'child:u-notes' }])
  })
  it('rework: Manager → child, with the reason', () => {
    expect(pulse((e) => e.type === 'rework_routed')).toMatchObject([{ edge: 'cmd:u-notes', reverse: false, tone: 'bad', label: '✗ rework: Add a sources section to every page' }])
  })
  it('split: asked up, decided down', () => {
    expect(pulse((e) => e.type === 'split_proposed')).toMatchObject([{ edge: 'cmd:u-practice', reverse: true, label: 'asks to split into 2' }])
    expect(pulse((e) => e.type === 'split_decided')).toMatchObject([{ edge: 'cmd:u-practice', reverse: false, label: '✓ split approved' }])
  })
  it('alarm: from any depth straight to You, in red', () => {
    const p = pulse((e) => e.type === 'algedonic_signal_raised')
    expect(p).toMatchObject([{ edge: 'alarm', tone: 'signal', label: 'alarm: low on turns', flash: 'you' }])
    expect(pulse((e) => e.type === 'algedonic_signal_raised', 'u-practice')).toMatchObject([{ edge: 'alarm' }])
    // Outside the open unit: You still flashes.
    const { s, e } = at(vsm, (x) => x.type === 'algedonic_signal_raised')
    expect(diagramPulses(e, s, 'u-notes')).toMatchObject([{ edge: '', flash: 'you', tone: 'signal' }])
  })
  it('approval: up to You, and your answer back down', () => {
    expect(pulse((e) => e.type === 'approval_requested' && e.approval_id === 'ap-fetch')).toMatchObject([{ edge: 'you', reverse: true, label: 'approval: Fetch the AQA syllabus' }])
    expect(pulse((e) => e.type === 'approval_resolved' && e.approval_id === 'ap-fetch')).toMatchObject([{ edge: 'you', reverse: false, tone: 'good' }])
  })
  it('coordination: decisions and conflicts on the Coordinator links', () => {
    expect(pulse((e) => e.type === 'conflict_raised', 'u-practice').map((p) => p.edge)).toEqual(['co:u-quiz', 'co:u-cards'])
    expect(pulse((e) => e.type === 'interface_published')).toMatchObject([{ edge: 'if:i-style:u-notes' }, { edge: 'if:i-style:u-practice' }])
  })
  it('every pulse lands on an edge the diagram draws', () => {
    const s = foldEvents(vsm, 'p-vsm')
    for (const unit of ['u-root', 'u-practice', 'u-notes']) {
      const drawn = new Set(layoutDiagram(s, unit).edges.map((x) => x.id))
      for (const e of vsm) for (const p of diagramPulses(e, s, unit)) if (p.edge) expect(drawn, `${e.type} → ${p.edge} in ${unit}`).toContain(p.edge)
    }
  })
  it("an edge's hover card lists its recent messages in full, newest first", () => {
    const s = foldEvents(vsm, 'p-vsm')
    const h = edgeHistory(vsm, s, 'u-root')
    expect(h['cmd:u-notes'][0].text).toBe('Notes submitted: Sources added to every page (output/notes.md)')
    expect(h['cmd:u-notes'].some((x) => x.text === 'Rework for Notes: Add a sources section to every page')).toBe(true)
  })
})

describe('layout', () => {
  it('a worker: only the worker, with You and its Environment; no S2–S5', () => {
    const s = foldEvents(vsm, 'p-vsm')
    for (const unit of ['u-notes', 'u-quiz']) {
      const ids = layoutDiagram(s, unit).nodes.map((n) => n.id)
      expect(ids, unit).toEqual(['you', 'leaf', 'env'])
    }
  })
  it('a viable unit has its functions at any depth, decided by kind alone', () => {
    const s = foldEvents(vsm, 'p-vsm')
    for (const unit of ['u-root', 'u-practice']) {
      const ids = layoutDiagram(s, unit).nodes.map((n) => n.id)
      expect(ids, unit).toEqual(expect.arrayContaining(['s5', 's4', 's3', 's3*', 's2', 'workers']))
    }
    const frame = (unit: string) => layoutDiagram(s, unit).nodes.find((n) => n.kind === 'frame') as { count: number; viable: number }
    expect(frame('u-root')).toMatchObject({ count: 3, viable: 1 })
    expect(frame('u-practice')).toMatchObject({ count: 2, viable: 0 })
  })
  it("calls about a worker sit on the functions acting for it: the nearest viable ancestor, at any depth", () => {
    const s = foldEvents(vsm, 'p-vsm')
    expect(functionsOf(s, 'u-quiz')).toBe('u-practice')
    expect(functionsOf(s, 'u-notes')).toBe('u-root')
    expect(functionsOf(s, 'u-practice')).toBe('u-practice')
    expect(actingUnitOf(s, 'u-quiz', 's3*')).toBe('u-practice')
    expect(actingUnitOf(s, 'u-quiz', 'leaf')).toBe('u-quiz')
    expect(actingUnitOf(s, 'u-quiz', 's3*', 'u-x')).toBe('u-x')
  })
  it('children sit in balanced rows of at most six, inside the frame', () => {
    const s = foldEvents(big, 'p-big')
    const d = layoutDiagram(s, 'u-root')
    const kids = d.nodes.filter((n) => n.kind === 'child')
    expect(kids).toHaveLength(7)
    expect(new Set(kids.map((k) => k.y)).size).toBe(2)
    const frame = d.nodes.find((n) => n.id === 'workers')!
    for (const k of kids) {
      expect(k.x).toBeGreaterThanOrEqual(frame.x)
      expect(k.x + k.w).toBeLessThanOrEqual(frame.x + frame.w)
      expect(k.y + k.h).toBeLessThanOrEqual(frame.y + frame.h)
    }
  })
})

describe('role panel', () => {
  it("lists a role's calls in a unit, newest first, with what each produced", () => {
    const calls = callsOf(vsm, vsm.length, 'u-root', 's3*')
    expect(calls.map((c) => c.purpose)).toEqual(['audit Practice', 'audit Notes', 'audit Notes'])
    expect(calls[2].finished?.ok).toBe(true)
    expect(calls[2].produced.map((e) => e.type)).toContain('audit_completed')
  })
})
