import type { DriverFailureModel, UnitModel } from './state'

export type Stall =
  | { kind: 'driver'; failure: DriverFailureModel }
  | { kind: 'call'; failure: NonNullable<UnitModel['lastFailure']> }

/**
 * Why a unit has stopped, if it has. A driver failure (the role gave up and waits for Retry)
 * wins over a failed agent call (older engines, or a call that failed while the role carries on).
 */
export function stallOf(u: UnitModel): Stall | null {
  const d = u.driverFailures.at(-1)
  if (d) return { kind: 'driver', failure: d }
  if (u.lastFailure && Object.keys(u.activeCalls).length === 0 && u.state !== 'final') return { kind: 'call', failure: u.lastFailure }
  return null
}
