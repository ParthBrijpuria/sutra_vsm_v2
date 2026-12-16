import { createContext } from 'react'
import type { EffectBus } from './pulses'

export type ZoomTier = 'far' | 'mid' | 'near'

export const EffectsContext = createContext<EffectBus | null>(null)
export const ZoomTierContext = createContext<ZoomTier>('mid')

export function tierFor(zoom: number): ZoomTier {
  if (zoom < 0.62) return 'far'
  if (zoom > 1.3) return 'near'
  return 'mid'
}
