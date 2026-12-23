// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { foldUntil, quietStore } from '@/test/helpers'
import { FIXTURES } from '@/source/mock'
import { auditLine } from '@/lib/short'
import { ApprovalCard } from './project/approvals'
import { AuditResultView } from './project/contract-parts'
import { OutputPanel } from './project/output'

const audits = FIXTURES.unchecked.filter((e) => e.type === 'audit_completed').slice(-2)

describe('what was checked, and what was not', () => {
  it('tells run, read, not possible and accepted apart, and leaves old results as they were', () => {
    quietStore()
    const show = (result: (typeof audits)[number]['result']) => {
      const { container, unmount } = render(<AuditResultView result={result} contract={null} />)
      fireEvent.click(within(container).getAllByRole('button')[0])
      const text = container.textContent
      unmount()
      return text
    }
    const [asked, accepted] = audits.map((e) => show(e.result))
    for (const t of ["Couldn't be checked: c3", 'Checked by running it', 'Checked by reading only, not run']) expect(asked).toContain(t)
    expect(asked).not.toContain('failed')
    for (const t of ['✓ 2/3, 1 accepted unchecked', 'Accepted by you, not checked']) expect(accepted).toContain(t)
    const old = { ...audits[1].result, results: [{ criterion_id: 'c1', passed: true, evidence: '' }] }
    expect(show(old)).not.toMatch(/Checked|Accepted/)
    // A focused check names the units it rests on.
    const units = foldUntil('vsm').units
    const rests = { ...audits[1].result, results: [{ criterion_id: 'c1', passed: true, evidence: '', how: 'ran' as const, rests_on: ['u-notes'] }] }
    const { container, unmount } = render(<AuditResultView result={rests} contract={null} units={units} />)
    fireEvent.click(within(container).getAllByRole('button')[0])
    expect(container).toHaveTextContent(`Rests on the check of ${units['u-notes'].title}`)
    unmount()
    // A real failure, also one of Sutra's own checks, is never shown as "couldn't be checked".
    expect(auditLine({ ...audits[0].result, summary: "Fine.\nSutra's code checks failed: no manifest" })).toMatch(/^✗ failed/)
  })
  it('names what you accepted next to Ready, and only then', () => {
    quietStore()
    const { unmount } = render(<OutputPanel state={foldUntil('unchecked')} projectId="p-unchecked" />)
    expect(screen.getByTestId('accepted-unchecked')).toHaveTextContent('Not checked, accepted by you:The flashcards open in Anki on a phone')
    unmount()
    render(<OutputPanel state={foldUntil('vsm')} projectId="p-vsm" />)
    expect(screen.queryByTestId('accepted-unchecked')).toBeNull()
  })
  it('asks with no main button, and sends the choice', () => {
    const { source } = quietStore()
    const spy = vi.spyOn(source, 'decideApproval').mockResolvedValue(undefined)
    const s = foldUntil('unchecked', (e) => e.type === 'approval_resolved' && e.approval_id.startsWith('ap-unchecked'))
    const a = Object.values(s.approvals).find((x) => x.status === 'pending')!
    render(<ApprovalCard approval={a} state={s} projectId="p-unchecked" />)
    const accept = screen.getByRole('button', { name: 'Accept without a check' })
    expect(accept.className).toBe(screen.getByRole('button', { name: 'Try again' }).className)
    fireEvent.click(accept)
    expect(spy).toHaveBeenLastCalledWith('p-unchecked', a.id, expect.objectContaining({ approved: true, choice: 'accept without a check' }))
  })
})
