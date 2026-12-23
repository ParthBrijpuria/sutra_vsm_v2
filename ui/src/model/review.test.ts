import { describe, expect, it } from 'vitest'
import { FIXTURES } from '@/source/mock'
import type { SutraEvent } from './events'
import { foldEvents } from './fold'
import { describe as describeEvent, milestoneOf, parseAuditSummary } from './labels'
import { contractDiff } from '@/components/project/contract-parts'

const events = (): SutraEvent[] => {
  const base = FIXTURES.split
  let seq = base.at(-1)!.seq
  const ts = '2026-12-16T11:00:00Z'
  const ev = (e: Record<string, unknown>) => ({ seq: ++seq, ts, project_id: 'p-split', ...e }) as SutraEvent
  const first = base.find((e) => e.type === 'contract_signed' && e.contract.unit_id === 'u-be') as Extract<SutraEvent, { type: 'contract_signed' }>
  const request = ev({ unit_id: 'u-be', type: 'contract_review_requested', parent_unit_id: 'u-root', criterion_id: 'c1', trigger: 'leaf_blocked', reason: 'Needs a payments key' })
  return [
    ...base,
    request,
    ev({ unit_id: 'u-be', type: 'contract_reviewed', parent_unit_id: 'u-root', request_seq: request.seq, decision: 'revise', notes: 'Dropped payments' }),
    ev({ unit_id: 'u-root', type: 'contract_signed', contract: { ...first.contract, goal: 'API and storage' } }),
  ]
}

describe('contract reviews', () => {
  it('pairs the decision with its request and keeps every contract version', () => {
    const s = foldEvents(events())
    const u = s.units['u-be']
    expect(u.contractReviews).toHaveLength(1)
    expect(u.contractReviews[0]).toMatchObject({ parentId: 'u-root', criterionId: 'c1', trigger: 'leaf_blocked', outcome: { decision: 'revise', notes: 'Dropped payments' } })
    expect(u.contractVersions.map((v) => v.contract.goal)).toEqual(['API, storage and settlement logic', 'API and storage'])
    expect(u.contract?.goal).toBe('API and storage')
    expect(u.eventSeqs.slice(-3)).toEqual(events().slice(-3).map((e) => e.seq))
  })

  it('reads as review, decision and revision in the timeline', () => {
    const all = events()
    const s = foldEvents(all)
    const [request, reviewed, signed] = all.slice(-3)
    expect(describeEvent(request, s).text).toBe('Root reviewing criterion c1 of Backend (worker blocked): Needs a payments key')
    expect(describeEvent(reviewed, s).text).toBe("Revised Backend's contract: Dropped payments")
    expect(describeEvent(signed, s).text).toBe('Contract revised with Backend: API and storage')
    const firstSigned = all.find((e) => e.type === 'contract_signed' && e.contract.unit_id === 'u-be')!
    expect(describeEvent(firstSigned, s).text).toMatch(/^Contract signed with Backend/)
    expect(milestoneOf(request)?.label).toBe('Contract review')
    expect(milestoneOf({ ...reviewed, decision: 'escalate' } as SutraEvent)).toEqual({ tone: 'bad', label: 'Contract escalated' })
  })

  it('diffs two contracts by criterion, budget and interfaces', () => {
    const a = { id: 'k', unit_id: 'u', goal: 'G', acceptance: [{ id: 'c1', description: 'one' }, { id: 'c2', description: 'two' }], budget: { cost_usd: 1, turns: 10, seconds: 60 }, provides: ['i1'] }
    const b = { ...a, acceptance: [{ id: 'c1', description: 'one, better' }, { id: 'c3', description: 'three' }], budget: { ...a.budget, turns: 20 }, provides: ['i2'] }
    expect(contractDiff(a, b).map((r) => [r.label, r.before ?? null, r.after ?? null])).toEqual([
      ['Criterion c1', 'one', 'one, better'],
      ['Criterion c3', null, 'three'],
      ['Criterion c2', 'two', null],
      ['Budget', '$1.00 · 10 turns · 1m', '$1.00 · 20 turns · 1m'],
      ['Provides', null, 'i2'],
      ['Provides', 'i1', null],
    ])
    expect(contractDiff(a, a)).toEqual([])
  })
})

describe('audit summaries', () => {
  it('splits out code checks, the unchanged note and the audit key', () => {
    expect(parseAuditSummary("Sutra's code checks failed: manifest: no entry point; tests failed\nS3* says the tone is off.\nSutra audited files and contract 0123456789ab")).toEqual({
      unchanged: false,
      codeChecks: ['manifest: no entry point', 'tests failed'],
      text: 'S3* says the tone is off.',
    })
    expect(parseAuditSummary("Resubmitted unchanged (same files, same contract), so the last audit stands: Sutra's code checks failed: tests failed")).toEqual({
      unchanged: true,
      codeChecks: ['tests failed'],
      text: '',
    })
    expect(parseAuditSummary("The tone is off.\nSutra's code checks failed: no entry point; tests failed")).toEqual({
      unchanged: false,
      codeChecks: ['no entry point', 'tests failed'],
      text: 'The tone is off.',
    })
    expect(parseAuditSummary('Tests failed', true)).toEqual({ unchanged: true, codeChecks: null, text: 'Tests failed' })
    expect(parseAuditSummary('Looks good')).toEqual({ unchanged: false, codeChecks: null, text: 'Looks good' })
  })
})
