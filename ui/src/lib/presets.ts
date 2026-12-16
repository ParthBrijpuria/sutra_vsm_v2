import type { BudgetBundle } from '@/contracts/types'

/** Budget presets (sutra/core/settings.py BUDGET_PRESETS). */
export const BUDGET_PRESETS: Record<'small' | 'medium' | 'large', BudgetBundle> = {
  small: { cost_usd: 2, turns: 150, seconds: 30 * 60 },
  medium: { cost_usd: 10, turns: 600, seconds: 2 * 60 * 60 },
  large: { cost_usd: 40, turns: 2000, seconds: 6 * 60 * 60 },
}

export type PresetName = keyof typeof BUDGET_PRESETS

export const PRESET_LABEL: Record<PresetName, string> = { small: 'Small', medium: 'Medium', large: 'Large' }
