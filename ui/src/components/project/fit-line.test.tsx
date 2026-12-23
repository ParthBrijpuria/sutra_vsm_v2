// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { DEMO_FIXTURES } from '@/source/demo-fixtures'
import type { SutraEvent } from '@/model/events'
import { foldEvents } from '@/model/fold'
import { foldUntil } from '@/test/helpers'
import { FitLine, whyOf } from './fit-line'
import { SplitBadge, SplitBody, SplitDialog } from './split-card'

const vsm = DEMO_FIXTURES.vsm
const NEW = ['limits', 'remedy', 'alone', 'limit', 'settled']
/** The same project as a log from before limits were recorded. */
const old = JSON.parse(JSON.stringify(vsm.filter((e) => !['split_weighed', 'limit_reported', 'limit_decided'].includes(e.type)), (k, v) => (NEW.includes(k) ? undefined : v))) as SutraEvent[]
const atApproval = (events: SutraEvent[]) => foldEvents(events.slice(0, events.findIndex((e) => e.type === 'design_decided')))

describe('FitLine: why the work is one job or several', () => {
  it('says what stops one worker, and compares it with the split', () => {
    render(<FitLine why={whyOf(atApproval(vsm), 'u-root')!} />)
    const line = screen.getByTestId('fit-line')
    expect(line).toHaveTextContent('Split by craft')
    expect(line).toHaveTextContent('Too much work for one worker: Twelve topic pages')
    expect(line).toHaveTextContent('Worth splitting: The parts hardly depend on each other')
    expect(line).toHaveTextContent('One worker: $4.60, 1h 50m. Split: $6.50, 55m.')
    expect(line).toHaveTextContent('Difficulty: 55%')
    expect(line).toHaveTextContent('Order: Style guide first')
    expect(screen.getByTestId('settled')).toHaveTextContent('numbered as in the syllabus')
    fireEvent.click(screen.getByRole('button', { name: /Worth splitting/ }))
    const table = screen.getByTestId('comparison')
    for (const text of ['Cost$4.60$6.50', 'Time1h 50m55m', '9 steps to plan, check and join', 'ready in half the time']) expect(table).toHaveTextContent(text)
  })

  it('one worker: nothing stops it, or the split was not worth it', () => {
    const s = atApproval(vsm)
    s.intake.structure = null
    s.intake.weighing = { ...s.intake.weighing!, divide: false, reason: 'The plan did most of it.' }
    const { unmount } = render(<FitLine why={whyOf(s, 'u-root')!} />)
    expect(screen.getByTestId('fit-line')).toHaveTextContent('One worker does it')
    expect(screen.getByTestId('fit-line')).toHaveTextContent(/Not worth splitting: The plan did most of it\..*considered because of this\. Too much work/)
    expect(screen.getByTestId('fit-line')).not.toHaveTextContent('you chose this')
    unmount()
    s.intake.weighing = null
    s.intake.analysis = { ...s.intake.analysis!, limits: [], remedy: 'go_on' }
    render(<FitLine why={whyOf(s, 'u-root')!} />)
    expect(screen.getByTestId('fit-line')).toHaveTextContent('One worker does it · nothing stops one worker from doing it all')
  })

  it('an old log shows the chance and the reason, as before', () => {
    render(<FitLine why={whyOf(atApproval(old), 'u-root')!} />)
    const line = screen.getByTestId('fit-line')
    expect(line).toHaveTextContent('Split by craft · one unit alone has a 55% chance of doing this well')
    expect(line).not.toHaveTextContent('Difficulty')
    const end = foldEvents(old)
    expect(whyOf(end, 'u-practice')).toMatchObject({ split: true, axis: 'craft', fit: { chance: 60 }, basis: null })
    expect(whyOf(end, 'u-notes')).toBeNull() // nobody judged it
  })

  it('a v0.1 run has no estimate, only the split and its reason', () => {
    const s = foldUntil('split')
    expect(whyOf(s, 'u-root')).toMatchObject({ split: true, axis: 'technology', fit: null, basis: null })
  })
})

it('the running diagram says in one line why it is one worker or a split, and opens the full reason', () => {
  const s = atApproval(vsm)
  s.intake.structure = null
  s.intake.weighing = null
  s.intake.analysis = { ...s.intake.analysis!, limits: [], remedy: 'go_on' }
  const { unmount } = render(<><SplitBadge full state={s} unitId="u-root" onOpen={() => {}} /><SplitDialog state={s} unitId="u-root" onClose={() => {}} /></>)
  expect(screen.getByTestId('split-badge')).toHaveTextContent('one worker: nothing stops it from doing it all · why?')
  expect(screen.getByRole('dialog')).toHaveTextContent(/Why one worker does it.*One worker needs about/)
  unmount()
  render(<SplitBadge full state={foldEvents(vsm)} unitId="u-root" onOpen={() => {}} />)
  expect(screen.getByTestId('split-badge')).toHaveTextContent('split ×3: too much work for one worker · why?')
})

it('a split that was refused later is the reason it is still one worker, said once', () => {
  const s = foldEvents(vsm)
  const u = s.units['u-practice']
  u.children = []
  const sp = u.splits[0]
  sp.weighing = { ...sp.weighing!, divide: false, reason: 'The names were most of the job.' }
  sp.verdict = { ...sp.verdict!, verdict: 'reject', reason: 'The names were most of the job. Already decided: names' }
  render(<><SplitBadge full state={s} unitId="u-practice" onOpen={() => {}} /><SplitDialog state={s} unitId="u-practice" onClose={() => {}} /></>)
  expect(screen.getByTestId('split-badge')).toHaveTextContent("one worker: splitting isn't worth it · why?")
  expect(screen.getByRole('dialog')).toHaveTextContent(/A split was considered and not done.*Not worth splitting: The names were most of the job/)
  expect(screen.getByRole('dialog')).not.toHaveTextContent('Already decided')
})

it('a plan sent back, or refused for another reason, is not called not worth it', () => {
  const s = foldEvents(vsm)
  const u = s.units['u-practice']
  u.children = []
  const sp = u.splits[0]
  sp.weighing = undefined
  sp.verdict = { ...sp.verdict!, verdict: 'reject', again: true, reason: 'The website is missing.' }
  const { unmount } = render(<><SplitBadge full state={s} unitId="u-practice" onOpen={() => {}} /><SplitDialog state={s} unitId="u-practice" onClose={() => {}} /></>)
  expect(screen.getByTestId('split-badge')).toHaveTextContent('one worker: its split plan was sent back · why?')
  expect(screen.getByRole('dialog')).toHaveTextContent(/sent back to be corrected.*The website is missing/)
  unmount()
  sp.verdict = { ...sp.verdict, again: false }
  render(<SplitBadge full state={s} unitId="u-practice" onOpen={() => {}} />)
  expect(screen.getByTestId('split-badge')).toHaveTextContent('one worker: a split was refused · why?')
})

it('one worker because the user chose it over the split', () => {
  const s = foldEvents(vsm)
  s.units['u-root'].children = []
  render(<><SplitBadge full state={s} unitId="u-root" onOpen={() => {}} /><FitLine why={whyOf(s, 'u-root')!} /></>)
  expect(screen.getByTestId('split-badge')).toHaveTextContent('one worker: you chose this · why?')
  expect(screen.getByTestId('fit-line')).toHaveTextContent('One worker does it · you chose this')
  expect(screen.getByTestId('fit-line')).not.toHaveTextContent('Splitting was considered because of this')
})

it('shows the limit the split was weighed for, not another one its plan named', () => {
  const limit = { kind: 'too_much_work', evidence: 'Two hundred pages', threatens: [] }
  const events = JSON.parse(JSON.stringify(vsm)) as SutraEvent[]
  for (const e of events) {
    if (e.type === 'split_proposed' && e.unit_id === 'u-practice') e.proposal.limit = { ...limit, kind: 'short_budget' } as typeof e.proposal.limit
    if (e.type === 'split_weighed' && e.unit_id === 'u-practice') e.limit = limit as typeof e.limit
  }
  expect(whyOf(foldEvents(events), 'u-practice')!.basis!.limits).toEqual([limit])
})

describe('SplitBody', () => {
  const body = (events: SutraEvent[]) => {
    const u = foldEvents(events).units['u-practice']
    render(<SplitBody unit={u} split={u.splits[0]} />)
    return screen.getByTestId('split-card')
  }
  it('shows the limit, the comparison and a plain verdict', () => {
    const card = body(vsm)
    for (const text of ['One worker takes too long: You need the kit this week', 'A quiz per topic', '7 steps to plan, check and join', 'same topic names', 'Approved', 'Difficulty: 60%']) expect(card).toHaveTextContent(text)
    expect(card).not.toHaveTextContent(/S3|S4/)
  })
  it('an old split reads as before', () => {
    const card = body(old)
    expect(card).toHaveTextContent("S3's verdict: approve · by u-root")
    expect(card).toHaveTextContent('One unit alone: 60% chance of doing it well.')
  })
})
