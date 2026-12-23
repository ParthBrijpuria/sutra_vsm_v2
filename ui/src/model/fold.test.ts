import { describe, expect, it } from 'vitest'
import { FIXTURES } from '@/source/mock'
import type { SutraEvent } from './events'
import { applyEvent, foldEvents, leftOf } from './fold'
import { Replayer } from './replayer'

describe('fixtures', () => {
  it('loads the three recordings and the five generated projects', () => {
    expect(Object.keys(FIXTURES).sort()).toEqual(['ask', 'big', 'failed', 'short', 'small', 'split', 'unchecked', 'vsm'])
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

describe('fold: an early end', () => {
  it('keeps the unfinished folder through the second report, and forgets it once the project runs again', () => {
    const s = foldEvents(FIXTURES.failed)
    const at = { project_id: s.project.id, ts: '2026-01-01T00:00:00Z', unit_id: null }
    const apply = (seq: number, e: object) => applyEvent(s, { ...at, seq, ...e } as SutraEvent)
    apply(901, { type: 'run_report_written', path: 'output/run-report.md', unfinished: 'output/unfinished' })
    apply(902, { type: 'run_report_written', path: 'output/run-report.md' })
    expect(s.unfinished).toBe('output/unfinished')
    apply(903, { type: 'project_status_changed', status: 'running', reason: '' })
    expect(s.unfinished).toBe('')
    expect(s.failure).toBeNull()
  })

  it("doesn't count a repeated failure as another one", () => {
    const s = foldEvents(FIXTURES.failed)
    const before = s.units['u-root'].failedAuditStreak
    applyEvent(s, { project_id: s.project.id, ts: '2026-01-01T00:00:00Z', unit_id: 'u-root', seq: 900, type: 'audit_completed', repeated: true, result: { unit_id: 'u-root', level: 'root', passed: false, results: [], summary: '' } } as SutraEvent)
    expect(s.units['u-root'].failedAuditStreak).toBe(before)
    expect(s.units['u-root'].audits.at(-1)?.repeated).toBe(true)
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

describe('fold: budget accounting', () => {
  const b = (cost_usd: number, turns: number, seconds: number) => ({ cost_usd, turns, seconds })
  const at = (s: number) => new Date(Date.UTC(2026, 0, 1, 0, 0, s)).toISOString()
  const run = (events: { type: string; [k: string]: unknown }[]) =>
    foldEvents(events.map((e, i) => ({ seq: i + 1, ts: at(0), project_id: 'p', ...e })) as unknown as SutraEvent[]).units
  // The same money moves one level down and two levels down: the rules know only parent links.
  const tree = [
    { type: 'unit_created', unit_id: 'top', parent_id: null, depth: 0, title: 'Top', path: '' },
    { type: 'budget_allocated', unit_id: 'top', from_unit_id: null, amount: b(10, 200, 1000), reserve: b(1.5, 30, 150) },
    { type: 'unit_created', unit_id: 'mid', parent_id: 'top', depth: 1, title: 'Mid', path: '' },
    { type: 'budget_allocated', unit_id: 'mid', from_unit_id: 'top', amount: b(6, 100, 800), reserve: b(1, 15, 120) },
    { type: 'unit_created', unit_id: 'low', parent_id: 'mid', depth: 2, title: 'Low', path: '' },
    { type: 'budget_allocated', unit_id: 'low', from_unit_id: 'mid', amount: b(2, 40, 600), reserve: b(0, 0, 0) },
  ]

  it('sets the reserve at the first allocation only, whatever later ones carry', () => {
    const u = run([
      ...tree,
      { type: 'budget_allocated', unit_id: 'mid', from_unit_id: 'top', amount: b(1, 10, 0), reserve: b(1, 15, 120) },
      { type: 'budget_allocated', unit_id: 'top', from_unit_id: null, amount: b(1, 10, 0), reserve: b(0, 0, 0) },
      { type: 'budget_allocated', unit_id: 'low', from_unit_id: 'mid', amount: b(1, 10, 0), reserve: b(0.5, 5, 5) },
    ])
    expect(u.top.budget.reserve).toEqual(b(1.5, 30, 150))
    expect(u.mid.budget.reserve).toEqual(b(1, 15, 120))
    expect(u.low.budget.reserve).toEqual(b(0, 0, 0))
    expect(u.mid.budget.allocated).toMatchObject({ cost_usd: 7, turns: 110 })
  })

  it.each([['mid', 'top'], ['low', 'mid']])('a draw moves money from the reserve of the giver (%s from %s)', (to, from) => {
    const before = run(tree)
    const u = run([...tree, { type: 'reserve_drawn', unit_id: to, from_unit_id: from, amount: b(0.4, 5, 60), reason: 'rework' }])
    expect(u[from].budget.reserve!.cost_usd).toBeCloseTo(before[from].budget.reserve!.cost_usd - 0.4)
    expect(u[from].budget.reserve!.turns).toBe(before[from].budget.reserve!.turns - 5)
    expect(u[from].budget.delegated.turns).toBe(before[from].budget.delegated.turns + 5)
    expect(u[to].budget.allocated.turns).toBe(before[to].budget.allocated.turns + 5)
  })

  it.each([['mid', 'top'], ['low', 'mid']])('a return moves money and turns back, but not time (%s to %s)', (from, to) => {
    const before = run(tree)
    const u = run([...tree, { type: 'budget_returned', unit_id: from, to_unit_id: to, amount: b(1.5, 30, 500) }])
    expect(u[from].budget.allocated).toEqual({ ...before[from].budget.allocated, cost_usd: before[from].budget.allocated.cost_usd - 1.5, turns: before[from].budget.allocated.turns - 30 })
    expect(u[to].budget.delegated.turns).toBe(before[to].budget.delegated.turns - 30)
    expect(u[to].budget.delegated.cost_usd).toBeCloseTo(before[to].budget.delegated.cost_usd - 1.5)
  })

  it.each([['top', 'mid'], ['mid', 'low']])('a plan sets what %s keeps for itself and the pot; only its own spending lowers the first', (id, below) => {
    const spend = (unit_id: string, usd: number) => ({ type: 'budget_consumed', unit_id, role: 's3', amount: b(usd, 5, 0) })
    const plan = { type: 'budget_planned', unit_id: id, own: b(0.75, 8, 0), pot: b(0.5, 40, 0), cases: {}, short: b(0, 0, 0), units: [] }
    expect(run(tree)[id].budget.own).toBeNull()
    const u = run([...tree, plan, spend(below, 1), spend(id, 0.25), spend(id, 0.25)])[id].budget
    expect(u.own).toEqual(b(0.25, 0, 0))
    expect(u.reserve).toEqual(b(0.5, 40, 0))
  })

  it('takes an overrun from the parent and up, until a top-up covers it', () => {
    const give = (unit_id: string, from: string | null, usd: number) => [
      { type: 'unit_created', unit_id, parent_id: from, depth: 0, title: unit_id, path: '' },
      { type: 'budget_allocated', unit_id, from_unit_id: from, amount: b(usd, 0, 0), reserve: b(0, 0, 0) },
    ]
    const left = (events: { type: string; [k: string]: unknown }[]) => Object.values(run(events)).map((u) => +leftOf(u.budget, 'cost_usd').toFixed(6))
    const spend = (unit_id: string, usd: number) => ({ type: 'budget_consumed', unit_id, role: 'leaf', amount: b(usd, 0, 0) })
    // One level down: w is $1 over, the top pays.
    expect(left([...give('top', null, 10), ...give('w', 'top', 4), spend('w', 5)])).toEqual([5, -1])
    // Two levels down: k has only $0.50 of it, so the other $0.50 comes from the top.
    const deep = [...give('top', null, 10), ...give('k', 'top', 4), ...give('w', 'k', 3.5), spend('w', 4.5)]
    expect(left(deep)).toEqual([5.5, -0.5, -1])
    const cover = [give('k', 'top', 0.5)[1], give('w', 'k', 1)[1]]
    expect(left([...deep, ...cover])).toEqual([5.5, 0, 0])
    // Nobody above can cover it: the others were given money that is gone.
    expect(left([...give('top', null, 10), ...give('a', 'top', 5), ...give('c', 'top', 3), ...give('d', 'top', 2), spend('a', 6)])).toEqual([-1, -1, 2.4, 1.6])
  })

  it('counts time once for calls side by side, and money and turns for each', () => {
    const spend = (unit_id: string, end: number, seconds: number) => ({ type: 'budget_consumed', unit_id, role: 'leaf', ts: at(end), amount: b(1, 10, seconds) })
    // mid 0-10 and 80-90, low 5-25; then a long one at the top covers 20-100 (it ends last).
    const u = run([...tree, spend('mid', 10, 10), spend('low', 25, 20), spend('mid', 90, 10), spend('top', 100, 80)])
    expect(u.low.budget.treeSpent).toEqual(b(1, 10, 20))
    expect(u.mid.budget.treeSpent).toEqual(b(3, 30, 35))
    expect(u.top.budget.treeSpent).toEqual(b(4, 40, 100))
  })
})
