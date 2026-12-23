// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { DEMO_FIXTURES } from '@/source/demo-fixtures'
import type { SutraEvent } from '@/model/events'
import { foldEvents } from '@/model/fold'
import { quietStore } from '@/test/helpers'
import { Composer } from './chat'

const vsm = DEMO_FIXTURES.vsm
const decided = vsm.findIndex((e) => e.type === 'design_decided')

it.each([
  ['a stopped project takes a change request', decided + 1, true],
  ['one cancelled before it was approved does not', decided, false],
])('%s', (_, until, open) => {
  quietStore()
  const at = { ...vsm[until], unit_id: null }
  const s = foldEvents([...vsm.slice(0, until), { ...at, type: 'project_cancelled' },
    { ...at, type: 'project_status_changed', status: 'failed', reason: 'Stopped by the user' }] as SutraEvent[])
  expect(s.project.cancelled && s.project.status).toBe('failed')
  render(<Composer state={s} projectId="p" />)
  const box = screen.getByRole<HTMLTextAreaElement>('textbox')
  expect(box.disabled).toBe(!open)
  expect(box.placeholder).toBe(open ? 'Ask a question, or request a change…' : 'This project was cancelled')
})
