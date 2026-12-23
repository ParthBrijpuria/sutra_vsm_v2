// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { DEMO_FIXTURES } from '@/source/demo-fixtures'
import { foldEvents } from '@/model/fold'
import { foldUntil } from '@/test/helpers'
import { FitLine, whyOf } from './fit-line'

const vsm = DEMO_FIXTURES.vsm

describe('FitLine: why the work is one job or several', () => {
  it('says the axis, the chance and the reason at the approval and on each unit that split', () => {
    const atApproval = foldEvents(vsm.slice(0, vsm.findIndex((e) => e.type === 'design_decided')))
    render(<FitLine why={whyOf(atApproval, 'u-root')!} />)
    const line = screen.getByTestId('fit-line')
    expect(line).toHaveTextContent('Split by craft')
    expect(line).toHaveTextContent('one unit alone has a 55% chance of doing this well')
    expect(line).toHaveTextContent('Order: Style guide first')
    const end = foldEvents(vsm)
    expect(whyOf(end, 'u-practice')).toMatchObject({ split: true, axis: 'craft', fit: { chance: 60 } })
    expect(whyOf(end, 'u-notes')).toBeNull() // nobody judged it
  })

  it('a v0.1 run has no estimate, only the split and its reason', () => {
    const s = foldUntil('split')
    expect(whyOf(s, 'u-root')).toMatchObject({ split: true, axis: 'technology', fit: null })
  })
})
