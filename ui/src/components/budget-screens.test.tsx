// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { foldUntil, quietStore } from '@/test/helpers'
import { FIXTURES } from '@/source/mock'
import type { SutraEvent } from '@/model/events'
import { applyEvent } from '@/model/fold'
import { IntakeView } from './intake/intake-view'
import { ApprovalCard } from './project/approvals'
import { UnitBudget } from './project/unit-budget'

describe('the plan at the approval', () => {
  it('says what is short and by how much, and can go on anyway', () => {
    const { source } = quietStore()
    const spy = vi.spyOn(source, 'decideDesign').mockResolvedValue(undefined)
    render(<IntakeView state={foldUntil('short')} projectId="p-short" />)
    const plan = screen.getByTestId('plan-budget')
    expect(plan).toHaveTextContent('Not enough: $1.00 short of the least this plan needs.')
    expect(plan).toHaveTextContent('Also tight: 210 turns short of what is expected.')
    fireEvent.click(screen.getByRole('button', { name: 'Go on anyway' }))
    expect(spy).toHaveBeenLastCalledWith('p-short', true, '', { structure: null, budget: null, go_on: true })
    fireEvent.click(within(plan).getByRole('button', { name: 'Raise to $7.50 (expected need)' }))
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument()
    expect(plan).toHaveTextContent('before your changes')
  })
  it('says "No estimate" for an old plan', () => {
    quietStore()
    render(<IntakeView state={foldUntil('split', (e) => e.type === 'approval_resolved')} projectId="p-split" />)
    expect(within(screen.getByTestId('plan-budget')).getAllByText('No estimate').length).toBeGreaterThan(0)
  })
})

describe('a unit’s budget', () => {
  it('counts only what a unit spent since its split against its own work', () => {
    quietStore()
    const s = foldUntil('vsm', (e) => e.type === 'unit_state_changed' && e.unit_id === 'u-quiz')
    const u = s.units['u-practice']
    const add = (e: object) => applyEvent(s, { seq: s.lastSeq + 1, ts: s.lastTs, project_id: 'p-vsm', unit_id: u.id, ...e } as SutraEvent)
    const spend = (cost_usd: number) => add({ type: 'budget_consumed', role: 's3', amount: { cost_usd, turns: 1, seconds: 1 } })
    const amount = (cost_usd: number) => ({ cost_usd, turns: 40, seconds: 400 })
    spend(0.5)
    add({ type: 'estimate_recorded', own_work: true, by_unit_id: u.id, by_role: 's3', reason: '', estimate: { minimum: amount(0.2), expected: amount(0.4), high: amount(0.6), activities: [], basis: 'breakdown' } })
    spend(0.15)
    render(<UnitBudget state={s} unit={u} projectId="p-vsm" />)
    expect(screen.getByText('To finish').parentElement).toHaveTextContent('$0.2539 turns')
  })
  it('leaves the margin for its units out of what is left for its own work', () => {
    quietStore()
    const s = foldUntil('vsm', (e) => e.type === 'unit_state_changed' && e.unit_id === 'u-quiz')
    const u = s.units['u-practice']
    const b = (cost_usd: number) => ({ cost_usd, turns: 40, seconds: 0 })
    // $1 left: $0.30 for its own work, $0.60 for its units, $0.10 unassigned.
    u.budget = { ...u.budget, allocated: b(3), delegated: { ...b(2), turns: 0 }, spent: { ...b(0), turns: 0 }, absorbed: { ...b(0), turns: 0 }, own: b(0.3), reserve: { ...b(0.6), turns: 0 } }
    u.estimates.at(-1)!.spentBefore = u.budget.spent
    render(<UnitBudget state={s} unit={u} projectId="p-vsm" />)
    expect(screen.getByText('Left for its own work').parentElement).toHaveTextContent('$0.40')
    u.budget.reserve!.cost_usd = 0.75
    render(<UnitBudget state={s} unit={u} projectId="p-vsm" />)
    expect(screen.getAllByTestId('unit-enough')[1]).toHaveTextContent('Short for its own work: it needs about $0.15 more to finish.')
  })
  it('compares what is left with what the work still needs, at every depth', () => {
    const { store } = quietStore()
    store.receive('p-vsm', FIXTURES.vsm)
    const whole = foldUntil('vsm', (e) => e.type === 'deliverable_submitted' && e.unit_id === 'u-quiz')
    const show = (id: string, s = whole) => {
      const { container, unmount } = render(<UnitBudget state={s} unit={s.units[id]} projectId="p-vsm" />)
      const text = container.textContent
      unmount()
      return text
    }
    expect(show('u-cards')).toContain('Short: it needs about $0.70 and 30 turns more to finish.')
    expect(show('u-practice')).toContain('It has enough to finish its own work.')
    // Just split, its own part not estimated yet: the old estimate of the whole job isn't held against it.
    expect(show('u-practice', foldUntil('vsm', (e) => e.type === 'unit_created' && e.unit_id === 'u-cards'))).not.toContain('Short')
    expect(show('u-quiz')).toContain('No estimate')
  })
})

it('shows a budget request on the alarm it caused, and can add what it asks for', () => {
  const { source } = quietStore()
  const spy = vi.spyOn(source, 'decideApproval').mockResolvedValue(undefined)
  const s = foldUntil('ask')
  const a = Object.values(s.approvals).find((x) => x.status === 'pending')!
  const { unmount } = render(<ApprovalCard approval={a} state={s} projectId="p-ask" />)
  const request = screen.getByTestId('budget-request')
  for (const t of ['Asks for $0.80 · 40 turns more', "Less than $0.40 · 20 turns more doesn't help.", '150 of 240 cards', 'The organic chemistry topics have no cards.'])
    expect(request).toHaveTextContent(t)
  expect(screen.getByRole('heading')).toHaveTextContent('Flashcards needs more budget than Sutra has left to give')
  fireEvent.click(screen.getByRole('button', { name: 'Add $0.80 · 40 turns' }))
  expect(spy).toHaveBeenLastCalledWith('p-ask', a.id, expect.objectContaining({ approved: true, choice: 'add budget' }))
  unmount()
  render(<ApprovalCard approval={{ ...a, toolInput: { request_id: 'another' } }} state={s} projectId="p-ask" />)
  expect(screen.queryByTestId('budget-request')).toBeNull()
  render(<UnitBudget state={s} unit={s.units['u-cards']} projectId="p-ask" />)
  expect(screen.getByTestId('budget-request')).toHaveTextContent('it waits for you')
  cleanup()
  // The units above have some of it: you add only what is missing.
  render(<ApprovalCard approval={{ ...a, toolInput: { ...a.toolInput, top_up: { cost_usd: 0.3, turns: 0, seconds: 0 } } }} state={s} projectId="p-ask" />)
  expect(screen.getByRole('button', { name: 'Add $0.30' })).toBeInTheDocument()
  expect(screen.getByTestId('budget-request')).toHaveTextContent('The units above it can give the rest.')
})
