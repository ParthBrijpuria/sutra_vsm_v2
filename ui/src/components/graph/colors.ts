import type { UnitState } from '@/contracts/types'

/** Unit state colours, shared by the graph and the panels (kept out of unit-node so panels don't pull in React Flow). */
export const STATE_COLOR: Record<UnitState, string> = {
  working: 'var(--state-working)',
  delivered: 'var(--state-delivered)',
  accepted: 'var(--state-accepted)',
  final: 'var(--state-final)',
}
