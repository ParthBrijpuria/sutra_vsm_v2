// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { FIXTURES } from '@/source/mock'
import { describe as told } from '@/model/labels'
import { outcomesOf } from '@/model/vsm'
import { foldUntil, quietStore } from '@/test/helpers'
import { SettingsView } from './settings/settings-view'
import { UnitDetail } from './project/unit-detail'

const quiz = (stop: string) => {
  const s = foldUntil('vsm', (e) => e.type === stop)
  return { s, u: s.units['u-quiz'] }
}

it('a waiting worker says what stops it and whom it waits for; then what was decided', () => {
  quietStore()
  const { s, u } = quiz('limit_decided')
  const { unmount } = render(<UnitDetail state={s} unit={u} projectId="p-vsm" onClose={() => {}} />)
  const card = screen.getByTestId('limit-report')
  for (const text of ['Information is missing', "doesn't say which equations", '84 questions', 'memory 6% full', 'Waiting for the Manager of Practice to decide']) expect(card).toHaveTextContent(text)
  expect(screen.getByText('Waiting for a decision')).toBeInTheDocument()
  unmount()
  const after = quiz('unit_state_changed-never')
  expect(after.u.limitReports).toHaveLength(1)
  render(<UnitDetail state={after.s} unit={after.u} projectId="p-vsm" onClose={() => {}} />)
  expect(screen.getByTestId('limit-report')).toHaveTextContent('Decision: give the worker advice')
  expect(screen.getByTestId('limit-report')).not.toHaveTextContent('Waiting')
})

it('the activity feed and the diagram tell all three in plain words', () => {
  const s = foldUntil('vsm')
  const text = (type: string) => told(FIXTURES.vsm.find((e) => e.type === type)!, s).text
  expect(text('split_weighed')).toMatch(/splitting is worth it\. The parts hardly/)
  expect(text('limit_reported')).toMatch(/is stuck\. Information is missing: The syllabus/)
  expect(text('limit_decided')).toMatch(/does now: give the worker advice\. The exam board/)
  const decided = FIXTURES.vsm.find((e) => e.type === 'limit_decided')!
  expect(outcomesOf(decided, s)).toMatchObject([{ unit: 'u-practice', role: 's3' }])
})

it('the settings hold how split work is checked and how many reports a worker may make', async () => {
  const { source } = quietStore()
  const save = vi.spyOn(source, 'putSettings')
  render(<SettingsView />)
  expect(await screen.findByRole('combobox', { name: 'Final check of split work' })).toHaveTextContent('Everything again')
  fireEvent.change(screen.getByLabelText(/Problem reports per worker/), { target: { value: '2' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(save).toHaveBeenCalledWith(expect.objectContaining({ limit_reports: 2, parent_check: 'full' }))
})
