// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { TooltipProvider } from '@/components/ui/tooltip'
import type { SutraEvent } from '@/model/events'
import { applyEvent } from '@/model/fold'
import { FIXTURES } from '@/source/mock'
import { foldUntil, quietStore } from '@/test/helpers'
import { Sidebar } from './shell/sidebar'
import { ApprovalCard, ApprovalsPanel } from './project/approvals'
import { Scrubber } from './graph/scrubber'
import { UnitDetail } from './project/unit-detail'
import { IntakeView } from './intake/intake-view'
import { ChangeRequestCard } from './project/chat'
import { FailureView } from './project/output'
import { GMAIL, SettingsView } from './settings/settings-view'

const flush = () => act(() => new Promise((r) => setTimeout(r, 0)))

describe('Sidebar', () => {
  it('groups projects into approval, ready and failed sections', async () => {
    const { store } = quietStore()
    // p-small waits at its design approval; p-split is finished; p-failed failed.
    const cut = FIXTURES.small.findIndex((x) => x.type === 'approval_resolved' && x.approval_id === 'ap-design')
    store.receive('p-small', FIXTURES.small.slice(0, cut))
    store.receive('p-split', FIXTURES.split)
    store.receive('p-failed', FIXTURES.failed)
    render(
      <TooltipProvider>
        <Sidebar route={{ name: 'home' }} />
      </TooltipProvider>,
    )
    await flush()
    const nav = screen.getByRole('navigation', { name: 'Projects' })
    const headings = within(nav)
      .getAllByText(/^(Needs your approval|Running|Ready|Failed)/)
      .map((h) => h.textContent?.replace(/\d+$/, ''))
    expect(headings).toEqual(['Needs your approval', 'Ready', 'Failed'])
    expect(within(nav).getByText(/campus food/)).toBeInTheDocument()
    expect(screen.getByText('New project')).toBeInTheDocument()
  })
})

describe('Approvals', () => {
  const pending = () => foldUntil('split', (e) => e.type === 'approval_resolved' && e.approval_id === 'ap-perm')

  it('offers once / unit / run / deny for a permission and sends the scope', async () => {
    const { source } = quietStore()
    const spy = vi.spyOn(source, 'decideApproval').mockResolvedValue(undefined)
    const s = pending()
    const a = s.approvals['ap-perm']
    expect(a.status).toBe('pending')
    render(<ApprovalCard approval={a} state={s} projectId="p-split" />)
    expect(screen.getByText('npm install', { selector: 'pre' })).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'For this unit' }))
    expect(spy).toHaveBeenLastCalledWith('p-split', 'ap-perm', expect.objectContaining({ approved: true, scope: 'unit' }))
    await user.click(screen.getByRole('button', { name: 'For this run' }))
    expect(spy).toHaveBeenLastCalledWith('p-split', 'ap-perm', expect.objectContaining({ approved: true, scope: 'run' }))
    await user.click(screen.getByRole('button', { name: 'Deny' }))
    expect(spy).toHaveBeenLastCalledWith('p-split', 'ap-perm', expect.objectContaining({ approved: false }))
  })

  it('shows a signal with its options and lists what is decided', async () => {
    const { source } = quietStore()
    const spy = vi.spyOn(source, 'decideApproval').mockResolvedValue(undefined)
    const s = foldUntil('split', (e) => e.type === 'approval_resolved' && e.approval_id === 'ap-sig')
    render(<ApprovalsPanel state={s} projectId="p-split" />)
    const card = screen.getByTestId('approval-ap-sig')
    expect(within(card).getByText(/Algedonic signal/)).toBeInTheDocument()
    await userEvent.setup().click(within(card).getByRole('button', { name: 'Grant' }))
    expect(spy).toHaveBeenLastCalledWith('p-split', 'ap-sig', expect.objectContaining({ approved: true, choice: 'grant' }))
    expect(screen.getByText('Decided')).toBeInTheDocument()
  })

  // The shape sutra/vsm/drivers/hold.py sends: tool_input = {amendment: CriterionReview}.
  const amend = (amendment: Record<string, unknown>) => {
    const s = foldUntil('split')
    const last = FIXTURES.split.at(-1)!
    applyEvent(s, {
      ...last, seq: last.seq + 1, unit_id: 'u-be', type: 'approval_requested', approval_id: `ap-amend-u-be-${last.seq}`, kind: 'escalation',
      title: 'Amend criterion c1 of Backend?',
      detail: '"Backend" keeps failing its audit on unchanged work, and its S3 proposes to amend an acceptance criterion.\n\nNow: [c1] Backend works as described\nProposed: [c1] Settlement totals match to the paisa\nWhy: Untestable as written\n\nAccept to re-sign the contract with the amendment and audit the work once more; reject to keep the criterion.',
      tool_name: null, tool_input: { amendment }, options: ['accept the amendment', 'reject the amendment and keep the criterion'], change_request_id: null, signal_id: null,
    } as SutraEvent)
    return { s, a: s.approvals[`ap-amend-u-be-${last.seq}`] }
  }

  it('shows a criteria amendment as old → new with the reason, and sends the choice', async () => {
    const { source } = quietStore()
    const spy = vi.spyOn(source, 'decideApproval').mockResolvedValue(undefined)
    const { s, a } = amend({ decision: 'revise', criterion_id: 'c1', revised_criterion: { id: 'c1', description: 'Settlement totals match to the paisa', check: 'pytest tests/test_settle.py' }, parent_criterion: null, guidance: '', reason: 'Untestable as written' })
    render(<ApprovalCard approval={a} state={s} projectId="p-split" />)
    expect(screen.getByTestId('amendment-before')).toHaveTextContent('c1Backend works as described')
    expect(screen.getByTestId('amendment-before')).toHaveClass('line-through')
    expect(screen.getByTestId('amendment-after')).toHaveTextContent('Settlement totals match to the paisa')
    expect(screen.getByTestId('amendment-after')).toHaveTextContent('pytest tests/test_settle.py')
    expect(screen.getByTestId('amendment-diff')).toHaveTextContent('Why: Untestable as written')
    // The detail's Now/Proposed/Why lines aren't repeated under the diff.
    expect(screen.queryByText(/^Now: \[c1\]/)).toBeNull()
    expect(screen.getByText(/keeps failing its audit on unchanged work/)).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Reject the amendment and keep the criterion' }))
    expect(spy).toHaveBeenLastCalledWith('p-split', a.id, expect.objectContaining({ approved: false, choice: 'reject the amendment and keep the criterion' }))
    await user.click(screen.getByRole('button', { name: 'Accept the amendment' }))
    expect(spy).toHaveBeenLastCalledWith('p-split', a.id, expect.objectContaining({ approved: true, choice: 'accept the amendment' }))
  })

  it('shows a waived criterion and a plain escalation without a diff', () => {
    quietStore()
    const { s, a } = amend({ decision: 'revise', criterion_id: 'c1', revised_criterion: null, reason: 'Covered by the root check' })
    const { unmount } = render(<ApprovalCard approval={a} state={s} projectId="p-split" />)
    expect(screen.getByTestId('amendment-after')).toHaveTextContent('Waive this criterion')
    unmount()
    const plain = { ...a, toolInput: null }
    render(<ApprovalCard approval={plain} state={s} projectId="p-split" />)
    expect(screen.queryByTestId('amendment-diff')).toBeNull()
    expect(screen.getByText(/Now: \[c1\] Backend works as described/)).toBeInTheDocument()
  })
})

describe('Scrubber', () => {
  function Harness({ events, onCursor }: { events: SutraEvent[]; onCursor: (n: number | null) => void }) {
    const [cursor, setCursor] = useState<number | null>(null)
    return (
      <Scrubber
        events={events}
        cursor={cursor}
        onCursor={(n) => {
          setCursor(n)
          onCursor(n)
        }}
      />
    )
  }

  it('moves through events from the keyboard and returns to live at the end', async () => {
    const events = FIXTURES.small
    const seen: (number | null)[] = []
    render(<Harness events={events} onCursor={(n) => seen.push(n)} />)
    const slider = screen.getByRole('slider', { name: 'Replay' })
    slider.focus()
    const user = userEvent.setup()
    await user.keyboard('{Home}')
    await user.keyboard('{ArrowRight}{ArrowRight}')
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    await user.keyboard('{ArrowLeft}')
    await user.keyboard('{End}')
    expect(seen).toEqual([0, 1, 2, 12, 11, null])
  })
})

describe('Scrubber without re-renders', () => {
  it('builds quick key presses on each other even before the parent re-renders', () => {
    const seen: (number | null)[] = []
    // The cursor prop never changes, like a parent whose render is still coalesced into the next frame.
    render(<Scrubber events={FIXTURES.small} cursor={0} onCursor={(n) => seen.push(n)} />)
    const slider = screen.getByRole('slider', { name: 'Replay' })
    fireEvent.keyDown(slider, { key: 'ArrowRight' })
    fireEvent.keyDown(slider, { key: 'ArrowRight', shiftKey: true })
    fireEvent.keyDown(slider, { key: 'ArrowLeft' })
    expect(seen).toEqual([1, 11, 10])
  })
})

describe('Unit detail', () => {
  it('shows the contract, audits and strikes superseded board decisions', async () => {
    quietStore()
    const s = foldUntil('split')
    const last = FIXTURES.split.at(-1)!
    applyEvent(s, {
      ...last,
      seq: last.seq + 1,
      unit_id: 'u-be',
      type: 'conflict_resolved',
      conflict_id: 'cf1',
      resolution: 'Paise only',
      escalated_to_s3: false,
      replaces: ['b1'],
    } as SutraEvent)
    render(
      <TooltipProvider>
        <UnitDetail state={s} projectId="p-split" unit={s.units['u-be']} onClose={() => {}} />
      </TooltipProvider>,
    )
    await flush()
    expect(screen.getByRole('heading', { name: 'S1.1 Backend' })).toBeInTheDocument()
    expect(screen.getByText('API, storage and settlement logic')).toBeInTheDocument()
    expect(screen.getByText('Backend works as described')).toBeInTheDocument()
    const b1 = screen.getByText(/float rupees/, { selector: 'li' })
    const b2 = screen.getByText(/integer paise/, { selector: 'li' })
    expect(b1).toHaveClass('line-through')
    expect(b2).not.toHaveClass('line-through')
  })
})

describe('Contract reviews', () => {
  const base = () => {
    const s = foldUntil('split')
    let seq = FIXTURES.split.at(-1)!.seq
    const ts = '2026-12-16T11:00:00Z'
    const ev = (e: Record<string, unknown>) => applyEvent(s, { seq: ++seq, ts, project_id: 'p-split', ...e } as SutraEvent)
    return { s, ev, next: () => seq + 1 }
  }

  it('shows the review, then the revised contract with a diff, and code checks apart from S3*', async () => {
    quietStore()
    const { s, ev, next } = base()
    ev({ unit_id: 'u-be', type: 'audit_completed', result: { unit_id: 'u-be', level: 'deliverable', passed: false, results: [],
      summary: "Sutra's code checks failed: deliverable manifest: entry point missing; tests: 2 failing\nThe API returns floats.\nSutra audited files and contract 0123456789ab" } })
    const requestSeq = next()
    ev({ unit_id: 'u-be', type: 'contract_review_requested', parent_unit_id: 'u-root', criterion_id: 'c1', trigger: 'repeated_failure', reason: 'Failed three audits on the same criterion' })
    const view = render(
      <TooltipProvider>
        <UnitDetail state={s} projectId="p-split" unit={s.units['u-be']} onClose={() => {}} />
      </TooltipProvider>,
    )
    await flush()
    const review = screen.getByTestId('contract-review')
    expect(review).toHaveTextContent('Root reviewing criterion c1')
    expect(review).toHaveTextContent('Failed three audits on the same criterion')
    expect(review).toHaveTextContent("Waiting for Root's S3")
    expect(screen.getByText('Under review')).toBeInTheDocument()
    expect(screen.queryByTestId('contract-revised')).toBeNull()

    ev({ unit_id: 'u-be', type: 'contract_reviewed', parent_unit_id: 'u-root', request_seq: requestSeq, decision: 'revise', notes: 'Amounts in paise' })
    ev({ unit_id: 'u-root', type: 'contract_signed', contract: { id: 'k-u-be-2', unit_id: 'u-be', goal: 'API, storage and settlement logic',
      acceptance: [{ id: 'c1', description: 'Backend works as described, amounts in integer paise', check: '' }],
      budget: { cost_usd: 3, turns: 150, seconds: 1800 }, provides: ['i-api'], consumes: [], notes: '' } })
    view.rerender(
      <TooltipProvider>
        <UnitDetail state={structuredClone(s)} projectId="p-split" unit={structuredClone(s.units['u-be'])} onClose={() => {}} />
      </TooltipProvider>,
    )
    await flush()
    expect(screen.getByTestId('contract-review')).toHaveTextContent('Revised: Amounts in paise')
    expect(screen.queryByText('Under review')).toBeNull()
    expect(screen.getByTestId('contract-revised')).toHaveTextContent('Revised')
    await userEvent.click(screen.getByRole('button', { name: /What changed/ }))
    const diff = screen.getByTestId('contract-diff')
    expect(within(diff).getByText('Backend works as described', { selector: '.line-through' })).toBeInTheDocument()
    expect(within(diff).getByText('Backend works as described, amounts in integer paise')).toBeInTheDocument()
    expect(diff).toHaveTextContent('Budget')

    await userEvent.click(screen.getByRole('tab', { name: 'Outputs' }))
    await userEvent.click(within(screen.getAllByTestId('audit-result').find((r) => r.textContent!.includes('✗'))!).getAllByRole('button')[0])
    const checks = screen.getByTestId('code-checks-failed')
    expect(within(checks).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['deliverable manifest: entry point missing', 'tests: 2 failing'])
    expect(screen.getByText('The API returns floats.')).toBeInTheDocument()
    expect(screen.queryByText(/Sutra audited files and contract/)).toBeNull()
  })
})

describe('Held unit', () => {
  it('asks for a note, sends it only when non-empty, and confirms Stop', async () => {
    const { source } = quietStore()
    const note = vi.spyOn(source, 'sendUnitNote').mockResolvedValue(undefined)
    const stop = vi.spyOn(source, 'stopUnit').mockResolvedValue(undefined)
    const s = foldUntil('split')
    const last = FIXTURES.split.at(-1)!
    applyEvent(s, { ...last, seq: last.seq + 1, unit_id: 'u-be', type: 'unit_held', reason: 'Audits keep failing on c1.', needs: 'note_or_stop' } as SutraEvent)
    render(
      <TooltipProvider>
        <ApprovalsPanel state={s} projectId="p-split" />
      </TooltipProvider>,
    )
    const card = screen.getByTestId('held-u-be')
    expect(card).toHaveTextContent('Waiting for your note')
    expect(card).toHaveTextContent('Backend')
    expect(card).toHaveTextContent('Audits keep failing on c1.')
    const send = within(card).getByRole('button', { name: /Send note/ })
    expect(send).toBeDisabled()
    const user = userEvent.setup()
    await user.type(within(card).getByRole('textbox', { name: 'Note for Backend' }), '   ')
    expect(send).toBeDisabled()
    await user.type(within(card).getByRole('textbox', { name: 'Note for Backend' }), 'Use integer paise')
    await user.click(send)
    expect(note).toHaveBeenLastCalledWith('p-split', 'u-be', 'Use integer paise')
    await user.click(within(card).getByRole('button', { name: /Stop Backend/ }))
    expect(stop).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    expect(stop).toHaveBeenLastCalledWith('p-split', 'u-be')
    expect(screen.queryByText('Nothing needs you right now.')).toBeNull()
  })
})

describe('Intake', () => {
  it('collects answers and sends them', async () => {
    const { source } = quietStore()
    const spy = vi.spyOn(source, 'answerIntake').mockResolvedValue(undefined)
    const s = foldUntil('small', (e) => e.type === 'intake_answered')
    render(<IntakeView state={s} projectId="p-small" />, { wrapper: TooltipProvider })
    await flush()
    const send = screen.getByRole('button', { name: 'Send answers' })
    expect(send).toBeDisabled()
    const user = userEvent.setup()
    await user.type(screen.getByRole('textbox', { name: /Who is the main audience\?/ }), 'Students')
    await user.click(send)
    expect(spy).toHaveBeenCalledWith('p-small', ['Students'], undefined, undefined)
  })

  it('shows the identity card and approves or redesigns', async () => {
    const { source } = quietStore()
    const spy = vi.spyOn(source, 'decideDesign').mockResolvedValue(undefined)
    const s = foldUntil('small', (e) => e.type === 'design_decided')
    render(<IntakeView state={s} projectId="p-small" />, { wrapper: TooltipProvider })
    await flush()
    const card = screen.getByTestId('identity-card')
    expect(within(card).getByText(/one-page report/)).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: /Edit/ }))
    await user.type(screen.getByPlaceholderText(/What should change/), 'Split research from writing')
    await user.click(screen.getByRole('button', { name: 'Redesign' }))
    expect(spy).toHaveBeenLastCalledWith('p-small', false, 'Split research from writing', undefined)
    await user.click(screen.getByRole('button', { name: 'Back' }))
    await user.click(screen.getByRole('button', { name: /Approve/ }))
    expect(spy).toHaveBeenLastCalledWith('p-small', true, '', { structure: null, budget: null })
  })
})

describe('Change request card', () => {
  it('edits and withdraws a queued change request', async () => {
    const { source } = quietStore()
    const edit = vi.spyOn(source, 'editChangeRequest').mockResolvedValue(undefined)
    const withdraw = vi.spyOn(source, 'removeChangeRequest').mockResolvedValue(undefined)
    const s = foldUntil('split', (e) => e.type === 'change_routed')
    const cr = Object.values(s.changeRequests)[0]
    cr.status = 'queued'
    cr.approvalId = null
    render(<ChangeRequestCard cr={cr} state={s} projectId="p-split" />)
    expect(screen.getByText(/Queued/)).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Edit change request' }))
    const box = screen.getByRole('textbox')
    await user.clear(box)
    await user.type(box, 'Add dark mode only')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(edit).toHaveBeenCalledWith('p-split', cr.id, 'Add dark mode only')
    await user.click(screen.getByRole('button', { name: 'Withdraw change request' }))
    expect(withdraw).toHaveBeenCalledWith('p-split', cr.id)
  })
})

describe('Failure view', () => {
  it('names the cause and sends a suggestion as a change request', async () => {
    const { source } = quietStore()
    const spy = vi.spyOn(source, 'sendFollowUp').mockResolvedValue(undefined as never)
    const s = foldUntil('failed')
    render(<FailureView state={s} projectId="p-failed" />)
    expect(screen.getByText(/budget ran out/i)).toBeInTheDocument()
    const first = s.failure!.suggestions[0]
    await userEvent.setup().click(screen.getByText(first.title))
    expect(spy).toHaveBeenCalledWith('p-failed', first.change_request, expect.objectContaining({ cost_usd: expect.any(Number) }))
  })
})

describe('Delivered unfinished', () => {
  it('says where the files are, without calling it a failure', async () => {
    const { source } = quietStore()
    const reveal = vi.spyOn(source, 'revealFile').mockResolvedValue(undefined)
    const s = foldUntil('failed')
    Object.assign(s, { failure: null, unfinished: 'output/unfinished' })
    s.project.statusReason = 'Delivered unfinished at your request'
    render(<FailureView state={s} projectId="p-failed" />)
    expect(screen.getByTestId('failure-cause')).toHaveTextContent('Delivered unfinished at your request')
    expect(screen.queryByText('The project failed')).toBeNull()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Show in folder' }))
    expect(reveal).toHaveBeenCalledWith('p-failed', 'output/unfinished')
  })
})

describe('Settings', () => {
  it('has no connectors by default, offers Gmail, and saves', async () => {
    const { source } = quietStore()
    const put = vi.spyOn(source, 'putSettings')
    render(
      <TooltipProvider>
        <SettingsView />
      </TooltipProvider>,
    )
    await screen.findByText('Settings')
    const box = screen.getByTestId('connectors')
    expect(within(box).getByText(/No connectors/)).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(within(box).getByRole('button', { name: /Add Gmail/ }))
    expect(within(box).getByText('Gmail')).toBeInTheDocument()
    expect(within(box).queryByRole('button', { name: /Add Gmail/ })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(put).toHaveBeenCalledWith(expect.objectContaining({ organisation_policy: expect.objectContaining({ allowed_connectors: [GMAIL] }) }))
  })
})

describe('Waiting chip', () => {
  it('names what the project waits on and hides once it moves on', async () => {
    quietStore()
    const { waitingOn, WaitingChip } = await import('./project/waiting-chip')
    expect(waitingOn(foldUntil('small', (e) => e.type === 'intake_answered'))?.kind).toBe('answer')
    expect(waitingOn(foldUntil('small', (e) => e.type === 'approval_resolved'))?.kind).toBe('design')
    expect(waitingOn(foldUntil('split', (e) => e.type === 'approval_resolved' && e.approval_id === 'ap-perm'))).toMatchObject({
      kind: 'approvals',
      text: '1 approval waiting for you',
    })
    expect(waitingOn(foldUntil('split'))).toBeNull()

    const s = foldUntil('small', (e) => e.type === 'intake_answered')
    const { rerender } = render(<WaitingChip head={s} projectId="p-small" replaying={false} />)
    expect(screen.getByTestId('waiting-chip')).toHaveTextContent('Waiting for your answer')
    // The design case is left to the sticky Approve bar, unless scrubbed back.
    const d = foldUntil('small', (e) => e.type === 'approval_resolved')
    rerender(<WaitingChip head={d} projectId="p-small" replaying={false} />)
    await flush()
    await act(() => new Promise((r) => setTimeout(r, 400)))
    expect(screen.queryByTestId('waiting-chip')).toBeNull()
    rerender(<WaitingChip head={d} projectId="p-small" replaying />)
    expect(screen.getByTestId('waiting-chip')).toHaveTextContent('Go live')
  })
})

describe('Call failure', () => {
  it('shows a failed call with nothing running instead of a busy shimmer', async () => {
    quietStore()
    const { CallFailure } = await import('./common/bits')
    const s = foldUntil('small', (e) => e.type === 'intake_questions_asked')
    const root = s.units['u-root']
    root.lastFailure = { role: 's4', purpose: 'activities', error: 'NoScriptedStep: no scripted step', seq: 7, ts: '' }
    render(<CallFailure unit={root} projectId="p-small" />)
    expect(screen.getByTestId('call-failure')).toHaveTextContent("Strategist (S4) couldn't finish “activities”")
    expect(screen.getByTestId('call-failure')).toHaveTextContent('Nothing is running for this unit now.')
  })
})

describe('Driver failure', () => {
  it('shows the failure with Retry, sends the failure seq, and clears once retried', async () => {
    const { source } = quietStore()
    const spy = vi.spyOn(source, 'retryUnit').mockResolvedValue(undefined)
    const { CallFailure } = await import('./common/bits')
    const { waitingOn } = await import('./project/waiting-chip')
    const { pendingForUser } = await import('@/store/store')
    const s = foldUntil('small', (e) => e.type === 'intake_questions_asked')
    const base = { ts: '2026-12-16T10:00:00Z', project_id: 'p-small', unit_id: 'u-root' }
    applyEvent(s, { ...base, seq: 900, type: 'driver_failed', role: 's4', trigger_seq: 6, error: 'NoScriptedStep: no scripted step', retryable: true } as SutraEvent)
    expect(pendingForUser(s)).toBe(1)
    expect(waitingOn(s)).toMatchObject({ kind: 'failure', text: "S4 couldn't finish in Root" })

    const { rerender } = render(<CallFailure unit={s.units['u-root']} projectId="p-small" />)
    const card = screen.getByTestId('call-failure')
    expect(card).toHaveTextContent("Strategist (S4) couldn't finish")
    expect(card).toHaveTextContent('NoScriptedStep')
    await userEvent.setup().click(within(card).getByRole('button', { name: /Retry/ }))
    expect(spy).toHaveBeenCalledWith('p-small', 'u-root', 900)

    applyEvent(s, { ...base, seq: 901, type: 'driver_retried', role: 's4', failure_seq: 900 } as SutraEvent)
    rerender(<CallFailure unit={{ ...s.units['u-root'] }} projectId="p-small" />)
    expect(screen.queryByTestId('call-failure')).toBeNull()
    expect(pendingForUser(s)).toBe(0)
  })

  it('offers no Retry when the failure is not retryable', async () => {
    quietStore()
    const { CallFailure } = await import('./common/bits')
    const s = foldUntil('small', (e) => e.type === 'intake_questions_asked')
    applyEvent(s, { ts: '', project_id: 'p-small', unit_id: 'u-root', seq: 900, type: 'driver_failed', role: 's3', trigger_seq: 6, error: 'bad input', retryable: false } as SutraEvent)
    render(<CallFailure unit={s.units['u-root']} projectId="p-small" />)
    expect(screen.queryByRole('button', { name: /Retry/ })).toBeNull()
    expect(screen.getByTestId('call-failure')).toHaveTextContent("can't be retried")
  })
})
