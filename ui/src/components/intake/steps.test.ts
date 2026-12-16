import { describe, expect, it } from 'vitest'
import { FIXTURES } from '@/source/mock'
import { foldEvents } from '@/model/fold'
import { intakeStep } from './intake-view'

describe('intakeStep', () => {
  it('moves forward through the small recording and never skips back', () => {
    const ev = FIXTURES.small
    const steps: string[] = []
    for (let n = 1; n <= ev.length; n++) {
      const s = foldEvents(ev.slice(0, n), 'p-small')
      if (s.intake.decision?.approved) break
      const st = intakeStep(s)
      if (steps.at(-1) !== st) steps.push(st)
    }
    expect(steps).toEqual(['goal', 'questions', 'identity', 'design', 'approve'])
  })
})
