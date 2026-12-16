import { createContext, useContext } from 'react'
import type { Role } from '@/contracts/types'
import type { SutraState } from '@/model/state'
import type { AgentStep } from '@/source/types'

export interface VsmContextValue {
  state: SutraState
  /** The unit whose diagram this is. */
  at: string
  /** The event clock now (ms): the last event's time, advanced by wall time while following live. */
  now: number
  live: boolean
  /** Read-only (the intake preview): nothing is clickable. */
  preview: boolean
  selectedRole: Role | null
  highlight: ReadonlySet<string>
  /** The latest streamed step per call, when the server streams them (stage d). */
  lastStep: (callId: string) => AgentStep | null
  onRole: (role: Role) => void
  onChild: (unitId: string) => void
  onYou: () => void
}

export const VsmContext = createContext<VsmContextValue | null>(null)

export function useVsm(): VsmContextValue {
  const v = useContext(VsmContext)
  if (!v) throw new Error('useVsm outside VsmContext')
  return v
}
