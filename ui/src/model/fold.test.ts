import { describe, expect, it } from 'vitest'
import { FIXTURES } from '@/source/mock'
import { foldEvents } from './fold'
import { Replayer } from './replayer'

describe('fixtures', () => {
  it('loads the three recordings and the two generated projects', () => {
    expect(Object.keys(FIXTURES).sort()).toEqual(['big', 'failed', 'small', 'split', 'vsm'])
    for (const events of Object.values(FIXTURES)) {
      const seqs = events.map((e) => e.seq)
      expect(seqs).toEqual([...seqs].sort((a, b) => a - b))
    }
  })
})

describe('fold: small', () => {
  const s = foldEvents(FIXTURES.small)
  it('ends Ready with a Final root holding unit and root checks', () => {
    expect(s.project.status).toBe('ready')
    expect(s.project.rootUnitId).toBe('u-root')
    const root = s.units['u-root']
    expect(root.state).toBe('final')
    expect(root.checks).toEqual({ unit: true, root: true })
    expect(root.kind).toBe('leaf')
    expect(Object.keys(root.activeCalls)).toHaveLength(0)
  })
  it('tracks intake, budget and the manifest', () => {
    expect(s.intake.questions).toHaveLength(1)
    expect(s.intake.answers).toEqual(['University students in India'])
    expect(s.intake.identity?.statement).toMatch(/one-page report/)
    expect(s.intake.decision?.approved).toBe(true)
    expect(s.units['u-root'].budget.allocated.cost_usd).toBe(2)
    expect(s.totals.spent.cost_usd).toBeCloseTo(0.54, 5)
    expect(s.intake.contract?.goal).toBe('Write the report')
    expect(s.intake.structure).toBeNull()
    expect(s.approvals['ap-design'].status).toBe('approved')
    expect(s.manifest?.items[0].name).toBe('Report')
    expect(s.snapshots.map((x) => x.label)).toEqual(['intake approved', 'final'])
  })
})

describe('fold: split', () => {
  const s = foldEvents(FIXTURES.split)
  it('builds the depth-2 tree', () => {
    expect(s.units['u-root'].children).toEqual(['u-be', 'u-fe', 'u-csv'])
    expect(s.units['u-be'].children).toEqual(['u-api', 'u-settle'])
    expect(s.units['u-be'].kind).toBe('viable')
    expect(s.units['u-settle'].depth).toBe(2)
    for (const id of ['u-root', 'u-be', 'u-fe', 'u-api', 'u-settle', 'u-csv']) expect(s.units[id].state).toBe('final')
  })
  it('records the conflict, rework, interface and split verdict', () => {
    expect(s.conflicts.cf1.resolution?.text).toMatch(/paise/)
    expect(s.rework).toHaveLength(1)
    expect(s.units['u-settle'].reworkCount).toBe(1)
    expect(s.interfaces['i-api'].via).toBe('u-root')
    expect(s.interfaces['i-api'].published?.valid).toBe(true)
    expect(s.units['u-be'].splits[0].verdict?.verdict).toBe('approve')
    expect(s.boards['u-be']).toHaveLength(2)
    const replaced = s.conflicts.cf1.resolution && FIXTURES.split.find((e) => e.type === 'conflict_resolved')
    if (replaced && replaced.type === 'conflict_resolved' && replaced.replaces?.length) {
      expect(s.boards['u-be'].filter((b) => b.supersededSeq !== null).map((b) => b.decision.id)).toEqual(replaced.replaces)
    }
    expect(s.units['u-fe'].blockedOn).toBeNull()
  })
  it('resolves approvals and links the signal and change request', () => {
    expect(s.approvalOrder).toEqual(['ap-design', 'ap-perm', 'ap-sig', 'ap-cr1'])
    expect(Object.values(s.approvals).every((a) => a.status === 'approved')).toBe(true)
    expect(s.approvals['ap-perm'].resolution?.scope).toBe('run')
    expect(s.approvals['ap-sig'].signalId).toBe('sig1')
    expect(s.approvals['ap-cr1'].changeRequestId).toBe('cr1')
    const cr = s.changeRequests.cr1
    expect(cr.status).toBe('completed')
    expect(cr.routes).toHaveLength(2)
    expect(cr.startCommit).toBe('3333333')
    expect(cr.endCommit).toBe('4444444')
    expect(cr.topUp?.cost_usd).toBe(3)
    expect(s.followUps.f1.answer?.text).toMatch(/rounding/)
  })
  it('rolls subtree spending up to ancestors', () => {
    const be = s.units['u-be'].budget
    const own = be.spent.cost_usd
    const kids = s.units['u-api'].budget.treeSpent.cost_usd + s.units['u-settle'].budget.treeSpent.cost_usd
    expect(be.treeSpent.cost_usd).toBeCloseTo(own + kids, 6)
    expect(s.units['u-root'].budget.treeSpent.cost_usd).toBeCloseTo(s.totals.spent.cost_usd, 6)
  })
})

describe('fold: failed', () => {
  const s = foldEvents(FIXTURES.failed)
  it('ends Failed with the failure analysis on the root', () => {
    expect(s.project.status).toBe('failed')
    expect(s.project.statusReason).toBe('Budget exhausted')
    expect(s.units['u-root'].failed).toBe(true)
    expect(s.failure?.suggestions.length).toBeGreaterThan(0)
    expect(s.signals[0].trigger).toBe('limit_exceeded')
    expect(s.approvals['ap-sig'].status).toBe('denied')
  })
})

describe('Replayer', () => {
  it('matches a full fold at every point, in any order of access', () => {
    const events = FIXTURES.split
    const r = new Replayer('p-split')
    r.push(...events)
    const order = [222, 5, 100, 101, 17, 0, 64, 63, 200, 222, 1]
    for (const n of order) {
      expect(r.stateAt(n)).toEqual(foldEvents(events.slice(0, n), 'p-split'))
    }
  })
  it('keeps checkpoints independent of returned states', () => {
    const r = new Replayer('p-small')
    r.push(...FIXTURES.small)
    const a = r.stateAt(20)
    const b = r.stateAt(25)
    b.project.name = 'changed'
    expect(a.project.name).not.toBe('changed')
    expect(r.stateAt(12).project.name).not.toBe('changed')
  })
  it('ignores duplicate events', () => {
    const r = new Replayer('p-small')
    r.push(...FIXTURES.small.slice(0, 10))
    r.push(...FIXTURES.small.slice(5, 20))
    expect(r.length).toBe(20)
  })
})

describe('fold: contract additions', () => {
  it('applies child identities and edits or withdraws queued change requests', () => {
    const base = FIXTURES.split.slice(0, 160)
    let seq = base[base.length - 1].seq
    const ts = base[base.length - 1].ts
    const extra = [
      { type: 'child_identity_written', unit_id: 'u-fe', policy: { kind: 'child_identity', forbidden: ['Spend money', 'Deploy'] }, written_by: 'u-root' },
      { type: 'follow_up_received', unit_id: null, follow_up_id: 'fx', text: 'Add charts' },
      { type: 'change_request_queued', unit_id: null, change_request_id: 'crx', follow_up_id: 'fx', text: 'Add charts', position: 1 },
      { type: 'change_request_edited', unit_id: null, change_request_id: 'crx', text: 'Add pie charts' },
      { type: 'change_request_queued', unit_id: null, change_request_id: 'cry', follow_up_id: 'fx', text: 'Remove me', position: 2 },
      { type: 'change_request_withdrawn', unit_id: null, change_request_id: 'cry' },
      { type: 'conflict_raised', unit_id: 'u-be', conflict: { id: 'cf2', description: 'x', unit_ids: ['u-api'] }, detected_by: 'agent' },
      { type: 'conflict_resolved', unit_id: 'u-be', conflict_id: 'cf2', resolution: 'Use paise', replaces: ['b1'] },
    ].map((e) => ({ ...e, seq: ++seq, ts, project_id: 'p-split' })) as unknown as typeof base
    const s = foldEvents([...base, ...extra])
    expect(s.units['u-fe'].policy.forbidden).toContain('Deploy')
    expect(s.changeRequests.crx.text).toBe('Add pie charts')
    expect(s.changeRequests.crx.edited).toBe(true)
    expect(s.changeRequests.cry.status).toBe('withdrawn')
    const board = s.boards['u-be']
    expect(board.find((b) => b.decision.id === 'b1')?.supersededSeq).not.toBeNull()
    expect(board.find((b) => b.decision.id === 'b2')?.supersededSeq).toBeNull()
  })
})

describe('fold: a cancelled project that reopens', () => {
  it('is not cancelled once a change request starts or it runs again (real p-d444fced)', () => {
    const last = FIXTURES.small[FIXTURES.small.length - 1]
    let seq = last.seq
    const base = () => ({ seq: ++seq, ts: last.ts, project_id: last.project_id, unit_id: null })
    const cancelled = [
      ...FIXTURES.small,
      { ...base(), type: 'project_cancelled' },
      { ...base(), type: 'project_status_changed', status: 'failed', reason: 'Out of budget' },
    ] as typeof FIXTURES.small
    expect(foldEvents(cancelled).project.cancelled).toBe(true)
    const reopened = [
      ...cancelled,
      { ...base(), type: 'change_request_queued', change_request_id: 'cr-1', follow_up_id: 'f-1', text: 'fix', position: 1 },
      { ...base(), type: 'change_request_started', change_request_id: 'cr-1' },
      { ...base(), type: 'project_status_changed', status: 'running', reason: '' },
    ] as typeof FIXTURES.small
    const s = foldEvents(reopened)
    expect(s.project.cancelled).toBe(false)
    expect(Object.values(s.units).some((u) => u.cancelled)).toBe(false)
  })
})
