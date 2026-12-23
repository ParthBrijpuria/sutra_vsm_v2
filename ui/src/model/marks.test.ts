import { describe, expect, it } from 'vitest'
import { FIXTURES } from '@/source/mock'
import { foldEvents } from '@/model/fold'
import { clusterLabel, clusterMarks, markColor, scrubberMarks, subtreeOf, type Mark } from '@/model/marks'

const vsm = FIXTURES.vsm
const head = foldEvents(vsm, 'p-vsm')
const marks = scrubberMarks(vsm, head)
const ofKind = (k: Mark['kind']) => marks.filter((m) => m.kind === k)

describe('scrubber marks', () => {
  it('has every kind, each at its event', () => {
    for (const k of ['work', 'audit', 'rework', 'split', 'approval', 'alarm'] as const) expect(ofKind(k).length, k).toBeGreaterThan(0)
    for (const m of marks) expect(m.i).toBeGreaterThanOrEqual(1)
    const [audit] = ofKind('audit')
    expect(vsm[audit.i - 1].type).toBe('audit_completed')
  })

  it('a call is a bar from its start to its finish, an approval until it is resolved', () => {
    for (const w of ofKind('work')) {
      const start = vsm[w.i - 1]
      expect(start.type).toBe('agent_call_started')
      if (w.end! < vsm.length) {
        const fin = vsm[w.end! - 1]
        expect(fin.type === 'agent_call_finished' && start.type === 'agent_call_started' && fin.call_id === start.call_id).toBe(true)
      }
      expect(w.target.kind).toBe('role')
    }
    const resolved = ofKind('approval').filter((a) => a.end! < vsm.length)
    expect(resolved.length).toBeGreaterThan(0)
    for (const a of resolved) expect(vsm[a.end! - 1].type).toBe('approval_resolved')
  })

  it('a question Sutra closed itself is not called declined', () => {
    const events = vsm.map((e) => (e.type === 'approval_resolved' ? { ...e, approved: false, choice: 'closed' } : e))
    const labels = scrubberMarks(events, foldEvents(events, 'p-vsm')).filter((m) => m.kind === 'approval').map((m) => m.label)
    expect(labels.join()).toContain('closed, no answer needed')
    expect(labels.join()).not.toContain('declined')
  })

  it('audits show pass or fail and select the Auditor; rework selects the Manager that routed it', () => {
    const audits = ofKind('audit')
    expect(audits.some((a) => a.ok) && audits.some((a) => a.ok === false)).toBe(true)
    expect(audits.find((a) => !a.ok)!.label.startsWith('✗')).toBe(true)
    expect(markColor(audits.find((a) => !a.ok)!)).toBe('var(--state-failed)')
    for (const a of audits) expect(a.target).toMatchObject({ kind: 'role', role: 's3*' })
    for (const r of ofKind('rework')) expect(r.target).toMatchObject({ kind: 'role', role: 's3' })
    for (const a of ofKind('alarm')) expect(a.target.kind).toBe('you')
  })

  it('drilled into a unit, only marks of that unit and its descendants are in focus', () => {
    const practice = subtreeOf(head, 'u-practice')!
    expect(practice.has('u-practice')).toBe(true)
    for (const c of head.units['u-practice'].children) expect(practice.has(c)).toBe(true)
    expect(practice.has('u-root')).toBe(false)
    expect(subtreeOf(head, 'u-root')).toBeNull() // the root: everything
    const clusters = clusterMarks(marks, vsm.length, 100_000, practice)
    const bright = clusters.filter((c) => c.bright)
    expect(bright.length).toBeGreaterThan(0)
    expect(bright.length).toBeLessThan(clusters.length)
    for (const c of bright) expect(c.marks.some((m) => m.units.some((u) => practice.has(u)))).toBe(true)
    expect(clusterMarks(marks, vsm.length, 100_000, null).every((c) => c.bright)).toBe(true)
  })

  it('a dense run clusters close marks, with a count in the label', () => {
    const big = FIXTURES.big
    const all = scrubberMarks(big, foldEvents(big, 'p-big'))
    const wide = clusterMarks(all, big.length, 1_000_000, null)
    const narrow = clusterMarks(all, big.length, 600, null)
    expect(narrow.length).toBeLessThan(wide.length)
    const points = narrow.filter((c) => c.lane === 'point')
    // no two point clusters closer than the gap
    const xs = points.map((c) => c.from * 600).sort((a, b) => a - b)
    for (let k = 1; k < xs.length; k++) expect(xs[k] - xs[k - 1]).toBeGreaterThanOrEqual(7 - 1e-9)
    const many = narrow.find((c) => c.marks.length > 1)!
    expect(clusterLabel(many)).toMatch(new RegExp(`^${many.marks.length} marks: `))
    expect(narrow.reduce((n, c) => n + c.marks.length, 0)).toBe(all.length) // nothing lost
  })

  it('a cluster leads with its most telling mark (an alarm over a call)', () => {
    const fake = (kind: Mark['kind'], i: number, ok?: boolean): Mark => ({ kind, i, ok, label: kind, units: ['u-root'], target: { kind: 'you', unit: 'u-root' } })
    const [c] = clusterMarks([fake('split', 10), fake('alarm', 11), fake('audit', 12, true)], 100, 100, null)
    expect(c.lead.kind).toBe('alarm')
    expect(c.marks).toHaveLength(3)
  })
})
